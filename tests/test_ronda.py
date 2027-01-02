import json
import subprocess
from datetime import datetime, timedelta, timezone
from email.message import Message
from io import BytesIO
from urllib.error import HTTPError

import pytest

from cotejo import descargar, descubrir, limpiar
from cotejo import ronda as modulo_ronda
from cotejo.agrupar import temas
from cotejo.cortesia import SitioOmitido
from cotejo.descargar import ErrorDescarga, obscura
from cotejo.modelos import Fuente
from cotejo.ronda import ronda
from cotejo.sello import verificar

# vectores_recientes mide desde el reloj real.
INICIO = datetime.now(timezone.utc)

UNA = Fuente("Una", "https://una.mx/feed")
DOS = Fuente("Dos", "https://dos.mx/feed")
A = "https://una.mx/a"
B = "https://una.mx/b"
C = "https://dos.mx/c"


def pagina(tema):
    parrafo = (
        f"La investigación sobre {tema} revisa contratos, aduanas y empresas "
        "que participaron en la operación durante los últimos años del sexenio. "
    )
    return (
        f"<html><head><title>{tema}</title></head><body><article>"
        f"<h1>{tema}</h1><p>{parrafo * 2}</p><p>Fin del reporte de {tema}.</p>"
        "</article></body></html>"
    )


class Web:
    """RSS y páginas de mentira."""

    def __init__(self, monkeypatch):
        self.feeds = {}
        self.paginas = {}
        self.pedidas = []
        monkeypatch.setattr(descubrir, "_bajar", self._rss)

    def publicar(self, fuente, *urls):
        items = "".join(f"<item><link>{url}</link></item>" for url in urls)
        self.feeds[fuente.rss] = f'<rss version="2.0"><channel>{items}</channel></rss>'
        for url in urls:
            self.paginas.setdefault(url, pagina(url))

    def _rss(self, url):
        if url not in self.feeds:
            raise OSError("sin conexión")
        return self.feeds[url].encode("utf-8")

    def descargar(self, url):
        self.pedidas.append(url)
        contenido = self.paginas[url]
        if isinstance(contenido, Exception):
            raise contenido
        return contenido


class Vectores:
    """Un vector distinto por texto: nada se parece a nada."""

    def __init__(self):
        self.textos = []

    def __call__(self, texto):
        self.textos.append(texto)
        vector = [0.0] * 32
        vector[len(self.textos) - 1] = 1.0
        return vector


@pytest.fixture
def web(monkeypatch):
    return Web(monkeypatch)


def correr(almacen, web, fuentes=(UNA, DOS), embeber=None, horas=0, **opciones):
    return ronda(
        list(fuentes),
        almacen,
        {"obscura": web.descargar},
        embeber or Vectores(),
        reloj=lambda: INICIO + timedelta(hours=horas),
        **opciones,
    )


def errores(almacen):
    return almacen._db.execute("SELECT fuente, mensaje FROM errores").fetchall()


def enlaces(almacen):
    return almacen._db.execute(
        "SELECT id, original_id, tipo FROM enlaces ORDER BY id"
    ).fetchall()


def test_guarda_las_notas_nuevas_con_vector(almacen, web):
    web.publicar(UNA, A, B)
    web.publicar(DOS, C)
    vectores = Vectores()

    resumen = correr(almacen, web, embeber=vectores)

    assert (resumen.nuevas, resumen.errores, resumen.sin_vector) == (3, 0, 0)
    assert len(vectores.textos) == 3  # uno por nota
    assert len(almacen.vectores_recientes(7)) == 3
    assert resumen.segundos >= 0


def test_una_fuente_rota_no_detiene_las_demas(almacen, web):
    web.publicar(DOS, C)  # el RSS de UNA no responde

    resumen = correr(almacen, web)

    assert (resumen.nuevas, resumen.errores) == (1, 1)
    assert almacen.id_ultima(C) is not None
    assert [fuente for fuente, _ in errores(almacen)] == ["Una"]


@pytest.mark.parametrize("fallo", [ErrorDescarga("403"), RuntimeError("raro")])
def test_una_nota_rota_no_detiene_las_demas(almacen, web, fallo):
    web.publicar(UNA, A, B)
    web.paginas[A] = fallo

    resumen = correr(almacen, web, fuentes=[UNA])

    assert (resumen.nuevas, resumen.errores) == (1, 1)
    assert almacen.id_ultima(B) is not None
    assert A in errores(almacen)[0][1]


def test_descargador_desconocido(almacen, web):
    rara = Fuente("Rara", "https://rara.mx/feed", descargador="puppeteer")
    web.publicar(rara, "https://rara.mx/x")
    web.publicar(DOS, C)

    resumen = correr(almacen, web, fuentes=[rara, DOS])

    assert (resumen.nuevas, resumen.errores) == (1, 1)
    assert web.pedidas == [C]
    assert "puppeteer" in errores(almacen)[0][1]


def test_pagina_sin_texto_se_descarta(almacen, web):
    web.publicar(UNA, A)
    web.paginas[A] = "<html><body><p>Acceso denegado</p></body></html>"

    resumen = correr(almacen, web, fuentes=[UNA])

    assert (resumen.descartadas, resumen.nuevas, resumen.errores) == (1, 0, 0)
    assert almacen.id_ultima(A) is None


def test_un_fallo_del_extractor_queda_en_errores(almacen, web, monkeypatch):
    web.publicar(UNA, A, B)

    def fallar(html, url, *resto):
        if url == A:
            raise RuntimeError("fallo interno")
        return limpiar.limpiar(html, url, *resto)

    monkeypatch.setattr(modulo_ronda, "limpiar_aparte", fallar)

    resumen = correr(almacen, web, fuentes=[UNA])

    assert (resumen.nuevas, resumen.errores, resumen.descartadas) == (1, 1, 0)
    [(fuente, mensaje)] = errores(almacen)
    assert fuente == "Una"
    assert A in mensaje and "fallo interno" in mensaje


def test_segunda_ronda_no_duplica(almacen, web):
    web.publicar(UNA, A, B)
    correr(almacen, web, fuentes=[UNA])
    web.pedidas.clear()

    resumen = correr(almacen, web, fuentes=[UNA], horas=1)

    assert web.pedidas == []
    assert (resumen.nuevas, resumen.versiones, resumen.sin_cambios) == (0, 0, 0)
    assert len(almacen.versiones(A)) == 1


def test_revisita_sin_cambios_marca_la_visita(almacen, web):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])

    resumen = correr(almacen, web, fuentes=[UNA], horas=7)
    web.pedidas.clear()
    correr(almacen, web, fuentes=[UNA], horas=8)  # aún no toca otra visita

    assert resumen.sin_cambios == 1
    assert web.pedidas == []
    assert len(almacen.versiones(A)) == 1


def test_revisita_de_una_nota_cambiada_crea_version(almacen, web):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])
    web.publicar(UNA, B)  # A ya salió del RSS
    web.paginas[A] = pagina("la versión corregida")

    resumen = correr(almacen, web, fuentes=[UNA], horas=7)

    assert (resumen.versiones, resumen.nuevas) == (1, 1)
    assert len(almacen.versiones(A)) == 2
    assert enlaces(almacen) == []


def test_revisita_aunque_el_rss_falle(almacen, web):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])
    del web.feeds[UNA.rss]

    resumen = correr(almacen, web, fuentes=[UNA], horas=7)

    assert (resumen.sin_cambios, resumen.errores) == (1, 1)


@pytest.mark.parametrize("contenido", [ErrorDescarga("403"), "<html></html>"])
def test_revisita_fallida_tambien_cuenta_como_visita(almacen, web, contenido):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])
    web.paginas[A] = contenido
    correr(almacen, web, fuentes=[UNA], horas=7)
    web.pedidas.clear()

    correr(almacen, web, fuentes=[UNA], horas=8)

    assert web.pedidas == []


def test_copia_y_parecida_se_enlazan(almacen, web):
    web.publicar(UNA, A, B)
    web.publicar(DOS, C)
    web.paginas[B] = web.paginas[A]

    # Mismo vector para todo: C, con otro texto, es parecida.
    resumen = correr(almacen, web, embeber=lambda texto: [1.0, 0.0])

    assert (resumen.nuevas, resumen.copias, resumen.parecidas) == (1, 1, 1)
    original = almacen.id_ultima(A)
    assert enlaces(almacen) == [
        (almacen.id_ultima(B), original, "copia"),
        # Empate de coseno entre A y su copia: clasificar toma la más nueva.
        (almacen.id_ultima(C), almacen.id_ultima(B), "parecida"),
    ]


def test_el_vector_se_calcula_antes_de_guardar(almacen, web):
    web.publicar(UNA, A, B)
    web.paginas[B] = web.paginas[A]  # copia: clasificar no pide su vector
    llamadas = []

    def embeber(texto):
        llamadas.append(texto)
        if len(llamadas) == 2:
            raise KeyboardInterrupt  # interrumpen la ronda durante el cálculo
        return [1.0, 0.0]

    with pytest.raises(KeyboardInterrupt):
        correr(almacen, web, fuentes=[UNA], embeber=embeber)

    assert almacen.id_ultima(A) is not None
    assert almacen.id_ultima(B) is None  # no queda una copia sin enlace


def test_deja_de_llamar_a_ollama_tras_tres_fallos(almacen, web):
    web.publicar(UNA, *[f"https://una.mx/{i}" for i in range(5)])
    llamadas = []

    resumen = correr(almacen, web, fuentes=[UNA], embeber=llamadas.append)

    assert len(llamadas) == 3
    assert (resumen.nuevas, resumen.sin_vector, resumen.errores) == (5, 5, 1)
    assert errores(almacen)[0][0] == "Ollama"


def test_los_fallos_de_ollama_deben_ser_seguidos(almacen, web):
    web.publicar(UNA, *[f"https://una.mx/{i}" for i in range(6)])
    respuestas = [None, None, [1.0, 0.0], None, None, [0.0, 1.0]]
    respuestas += [None, None, [1.0, 0.0], None]  # al completar las 4 que faltan

    resumen = correr(
        almacen, web, fuentes=[UNA], embeber=lambda texto: respuestas.pop(0)
    )

    assert respuestas == []
    assert (resumen.sin_vector, resumen.errores) == (3, 0)


def test_limite_de_notas_nuevas_por_fuente(almacen, web):
    web.publicar(UNA, A, B, "https://una.mx/d")
    web.publicar(DOS, C)
    web.paginas[A] = ErrorDescarga("403")  # no cuenta para el límite

    resumen = correr(almacen, web, limite=1)

    assert resumen.nuevas == 2
    assert web.pedidas == [A, B, C]


def muchas(fuente, n):
    base = fuente.rss.removesuffix("feed")
    return [f"{base}n{i}" for i in range(n)]


def test_un_429_corta_las_peticiones_a_ese_sitio(almacen, web):
    urls = muchas(UNA, 5)
    web.publicar(UNA, *urls)
    web.publicar(DOS, C)
    web.paginas[urls[1]] = ErrorDescarga("demasiadas", estado=429)

    resumen = correr(almacen, web)

    assert web.pedidas == [urls[0], urls[1], C]
    assert (resumen.nuevas, resumen.errores) == (2, 2)  # la nota y el aviso
    assert any("429" in m and "no se le pide más" in m for _, m in errores(almacen))


def test_tres_403_seguidos_cortan_las_peticiones_a_ese_sitio(almacen, web):
    urls = muchas(UNA, 6)
    web.publicar(UNA, *urls)
    for url in urls:
        web.paginas[url] = ErrorDescarga("prohibido", estado=403)

    resumen = correr(almacen, web, fuentes=[UNA])

    assert web.pedidas == urls[:3]
    assert resumen.errores == 4


def test_los_403_deben_ser_seguidos(almacen, web):
    urls = muchas(UNA, 6)
    web.publicar(UNA, *urls)
    for url in urls[0], urls[1], urls[3], urls[4]:
        web.paginas[url] = ErrorDescarga("prohibido", estado=403)

    correr(almacen, web, fuentes=[UNA])

    assert web.pedidas == urls


def test_un_429_en_el_rss_no_deja_pedir_ni_las_revisitas(
    almacen, web, monkeypatch
):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])
    web.pedidas.clear()

    def limitado(url):
        raise HTTPError(url, 429, "Too Many Requests", Message(), BytesIO(b""))

    monkeypatch.setattr(descubrir, "_bajar", limitado)
    resumen = correr(almacen, web, fuentes=[UNA], horas=7)

    assert web.pedidas == []
    assert resumen.errores == 2  # el RSS y el aviso
    assert any("no se le pide más" in m for _, m in errores(almacen))


def test_una_revisita_de_un_sitio_cerrado_no_cuenta_como_visita(almacen, web):
    web.publicar(UNA, A, B)
    correr(almacen, web, fuentes=[UNA])
    web.paginas[A] = web.paginas[B] = ErrorDescarga("demasiadas", estado=429)

    correr(almacen, web, fuentes=[UNA], horas=7)

    assert set(almacen.por_revisar(INICIO + timedelta(hours=7))) == {A, B}


@pytest.mark.parametrize("bloqueo", ["429", "portada"])
def test_ni_un_bloqueo_ni_la_portada_se_archivan_como_version(
    almacen, web, red, monkeypatch, bloqueo
):
    """Lo que vio la revisión final, con el descargador de verdad."""
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])

    visto = {"429": ("[429] GET " + A), "portada": "[200] GET https://una.mx/"}
    textos = ["Navigated", "", pagina("otra cosa"), visto[bloqueo] + " (9B)"]
    salida = "\n".join(
        json.dumps({"id": i, "result": {"content": [{"type": "text", "text": t}]}})
        for i, t in enumerate(textos, 1)
    )
    monkeypatch.setattr(
        descargar,
        "_ejecutar",
        lambda comando, entrada: subprocess.CompletedProcess(comando, 0, salida, ""),
    )
    web.descargar = obscura

    resumen = correr(almacen, web, fuentes=[UNA], horas=7)

    assert resumen.versiones == 0
    assert len(almacen.versiones(A)) == 1
    assert any(A in mensaje for _, mensaje in errores(almacen))


def test_la_ronda_agrupa_al_terminar(almacen, web):
    web.publicar(UNA, A)
    web.publicar(DOS, C)

    resumen = correr(almacen, web, embeber=lambda texto: [1.0, 0.0])

    assert resumen.agrupadas == 2
    [grupo] = temas(almacen, min_medios=1)
    assert len(grupo.notas) == 2


def test_una_nota_capturada_sin_ollama_se_agrupa_en_otra_ronda(almacen, web):
    web.publicar(UNA, A)
    web.publicar(DOS, C)
    primera = correr(almacen, web, embeber=lambda texto: None)
    assert (primera.sin_vector, primera.agrupadas) == (2, 0)

    segunda = correr(almacen, web, embeber=lambda texto: [1.0, 0.0])

    assert (segunda.nuevas, segunda.sin_vector, segunda.agrupadas) == (0, 0, 2)
    [grupo] = temas(almacen)
    assert len(grupo.notas) == 2
    assert enlaces(almacen) == []  # las parecidas solo se buscan al capturar


def test_un_fallo_al_completar_vectores_no_impide_agrupar(almacen, web, monkeypatch):
    web.publicar(UNA, A)

    def fallar(*args):
        raise RuntimeError("fallo")

    monkeypatch.setattr("cotejo.ronda.completar_vectores", fallar)
    resumen = correr(almacen, web, fuentes=[UNA])

    assert (resumen.agrupadas, resumen.selladas, resumen.errores) == (1, 1, 1)
    assert errores(almacen)[0][0] == "Vectores"


def test_la_ronda_usa_el_umbral_que_se_le_da(almacen, web):
    web.publicar(UNA, A, B)
    vectores = [[1.0, 0.0], [0.8, 0.6]]

    correr(almacen, web, fuentes=[UNA], embeber=lambda t: vectores.pop(0), umbral=0.9)

    assert len(temas(almacen, min_medios=1)) == 2


def test_un_fallo_al_agrupar_no_pierde_la_ronda(almacen, web, monkeypatch):
    web.publicar(UNA, A)

    def fallar(*args, **kwargs):
        raise RuntimeError("fallo")

    monkeypatch.setattr("cotejo.ronda.agrupar", fallar)
    resumen = correr(almacen, web, fuentes=[UNA])

    assert (resumen.nuevas, resumen.agrupadas, resumen.errores) == (1, 0, 1)
    assert errores(almacen)[0][0] == "Agrupación"


def test_una_ronda_solapada_no_enlaza_la_nota_consigo_misma(almacen, web):
    web.publicar(UNA, A)

    def embeber(texto):
        # Otra ronda guarda la misma nota mientras esta calcula su vector.
        otra = limpiar.limpiar(web.paginas[A], A, UNA.nombre, INICIO)
        almacen.guardar_vector(almacen.guardar(otra), [1.0, 0.0])
        return [1.0, 0.0]

    correr(almacen, web, fuentes=[UNA], embeber=embeber)

    assert enlaces(almacen) == []


def test_la_ronda_sella_al_terminar(almacen, web):
    web.publicar(UNA, A, B)

    assert correr(almacen, web, fuentes=[UNA]).selladas == 2
    assert correr(almacen, web, fuentes=[UNA]).selladas == 0
    assert verificar(almacen).integro


def test_un_fallo_al_sellar_no_pierde_la_ronda(almacen, web, monkeypatch):
    web.publicar(UNA, A)

    def fallar(*args):
        raise RuntimeError("fallo")

    monkeypatch.setattr("cotejo.ronda.sellar", fallar)
    resumen = correr(almacen, web, fuentes=[UNA])

    assert (resumen.nuevas, resumen.selladas, resumen.errores) == (1, 0, 1)
    assert errores(almacen)[0][0] == "Sello"
    assert not resumen.cadena_rota


def test_la_ronda_avisa_de_una_cadena_rota(almacen, web):
    web.publicar(UNA, A)
    assert not correr(almacen, web, fuentes=[UNA]).cadena_rota
    almacen._db.execute("DELETE FROM lotes")
    almacen._db.commit()

    resumen = correr(almacen, web, fuentes=[UNA])

    assert resumen.cadena_rota
    assert (resumen.selladas, resumen.errores) == (0, 1)


def test_la_ronda_anota_las_notas_que_no_pudo_sellar(almacen, web):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])
    almacen._db.execute("DELETE FROM hojas")
    almacen._db.execute("DELETE FROM lotes")
    almacen._db.execute("UPDATE notas SET fecha_declarada = 'x'")
    almacen._db.commit()

    resumen = correr(almacen, web, fuentes=[UNA])

    assert (resumen.selladas, resumen.errores) == (0, 1)
    assert errores(almacen)[-1][0] == "Sello"


def test_una_visita_sin_nota_no_detiene_la_ronda(almacen, web):
    web.publicar(UNA, A, B)
    correr(almacen, web, fuentes=[UNA])
    id = almacen.id_ultima(A)
    for tabla in ("temas", "hojas", "lotes", "notas"):
        filtro = "" if tabla == "lotes" else f" WHERE id = {id}"
        almacen._db.execute(f"DELETE FROM {tabla}{filtro}")
    almacen._db.commit()
    web.publicar(UNA, B)
    web.pedidas.clear()

    resumen = correr(almacen, web, fuentes=[UNA], horas=7)

    assert web.pedidas == [B]
    assert resumen.sin_cambios == 1


def test_un_enlace_que_la_base_no_admite_no_detiene_la_ronda(
    almacen, web, monkeypatch
):
    web.publicar(DOS, C)
    web.paginas[A] = pagina("algo")
    malo = "https://una.mx/\ud800\0"
    lista = {UNA.nombre: [malo, A], DOS.nombre: [C]}
    monkeypatch.setattr(modulo_ronda, "descubrir", lambda f: lista[f.nombre])

    resumen = correr(almacen, web)

    assert almacen.id_ultima(A) and almacen.id_ultima(C)
    assert (resumen.nuevas, resumen.errores, resumen.selladas) == (2, 1, 2)


def test_maximo_de_intentos_por_fuente(almacen, web, monkeypatch):
    monkeypatch.setattr(modulo_ronda, "MAXIMO_INTENTOS", 3)
    urls = muchas(UNA, 6)
    web.publicar(UNA, *urls)
    web.publicar(DOS, C)
    for url in urls:
        web.paginas[url] = RuntimeError("falla")

    resumen = correr(almacen, web, limite=1)

    assert web.pedidas == [*urls[:3], C]
    assert (resumen.nuevas, resumen.errores) == (1, 4)  # tres notas y el aviso


def test_lo_ya_archivado_no_gasta_intentos(almacen, web, monkeypatch):
    monkeypatch.setattr(modulo_ronda, "MAXIMO_INTENTOS", 2)
    web.publicar(UNA, *muchas(UNA, 4))

    correr(almacen, web, fuentes=[UNA])
    resumen = correr(almacen, web, fuentes=[UNA], horas=1)

    assert web.pedidas == muchas(UNA, 4)
    assert resumen.errores == 0


def test_plazo_por_fuente(almacen, web, monkeypatch, reloj):
    """Las revisitas no le quitan el tiempo a lo nuevo, ni una fuente a otra."""
    viejas, nuevas = muchas(UNA, 3), [A, B]
    web.publicar(UNA, *viejas)
    correr(almacen, web, fuentes=[UNA])
    web.publicar(UNA, *nuevas)
    web.publicar(DOS, C)
    web.pedidas.clear()
    monkeypatch.setattr(modulo_ronda, "time", reloj)
    descargar = web.descargar

    def lenta(url):
        reloj.sleep(modulo_ronda.PLAZO_FUENTE)
        return descargar(url)

    web.descargar = lenta
    resumen = correr(almacen, web, horas=7)

    assert web.pedidas == [viejas[0], nuevas[0], C]
    assert resumen.errores == 2
    # Lo que no dio tiempo a revisar sigue pendiente.
    assert almacen.por_revisar(INICIO + timedelta(hours=7)) == viejas[1:]


def test_un_sitio_que_pide_demasiada_pausa_se_omite_con_un_aviso(almacen, web):
    urls = muchas(UNA, 5)
    web.publicar(UNA, *urls)
    web.publicar(DOS, C)
    for url in urls:
        web.paginas[url] = SitioOmitido("pide esperar 999 s")

    resumen = correr(almacen, web)

    assert web.pedidas == [urls[0], C]
    assert (resumen.nuevas, resumen.errores) == (1, 2)


def test_si_el_rss_pide_demasiada_pausa_no_se_piden_sus_notas(
    almacen, red, reloj, monkeypatch
):
    red.cuerpos["https://una.mx/robots.txt"] = b"User-agent: *\nCrawl-delay: 9999"
    bajadas = []

    resumen = ronda([UNA], almacen, {"obscura": bajadas.append}, Vectores())

    assert (bajadas, reloj.pausas, resumen.errores) == ([], [], 2)
    assert red.urls() == ["https://una.mx/robots.txt"]


# --- Desapariciones


@pytest.mark.parametrize("estado", [404, 410])
def test_una_revisita_404_o_410_queda_como_ausencia(almacen, web, estado):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])
    original = web.paginas[A]
    web.paginas[A] = ErrorDescarga("no está", estado)
    correr(almacen, web, fuentes=[UNA], horas=7)

    (ausencia,) = almacen.ausencias()
    assert (ausencia.url, ausencia.estado, ausencia.vuelta) == (A, estado, None)
    assert ausencia.primera == INICIO + timedelta(hours=7)
    assert len(almacen.versiones(A)) == 1

    web.paginas[A] = original
    correr(almacen, web, fuentes=[UNA], horas=14)

    (ausencia,) = almacen.ausencias()
    assert ausencia.vuelta == INICIO + timedelta(hours=14)


@pytest.mark.parametrize("estado", [None, 403, 429, 500, 503])
def test_otros_fallos_no_son_ausencias(almacen, web, estado):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])
    web.paginas[A] = ErrorDescarga("fallo", estado)
    correr(almacen, web, fuentes=[UNA], horas=7)

    assert almacen.ausencias() == []


def test_un_404_de_una_nota_nunca_archivada_no_es_ausencia(almacen, web):
    web.publicar(UNA, A)
    web.paginas[A] = ErrorDescarga("no está", 404)
    correr(almacen, web, fuentes=[UNA])

    assert almacen.ausencias() == []


def test_una_pagina_sin_texto_no_cierra_la_ausencia(almacen, web):
    web.publicar(UNA, A)
    correr(almacen, web, fuentes=[UNA])
    web.paginas[A] = ErrorDescarga("no está", 404)
    correr(almacen, web, fuentes=[UNA], horas=7)
    web.paginas[A] = "<html></html>"
    correr(almacen, web, fuentes=[UNA], horas=14)

    assert almacen.ausencias()[0].vuelta is None
