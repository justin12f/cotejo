"""Captura del archivo antiguo de un medio a partir de sus sitemaps."""

import gzip
import json
from datetime import datetime, timezone

import pytest

from cotejo import historico
from cotejo.descargar import ErrorDescarga
from cotejo.modelos import Fuente, Nota

AHORA = datetime(2027, 1, 2, tzinfo=timezone.utc)
INDICE = "https://medio.mx/sitemap_index.xml"


def _mapa(*urls, indice=False):
    raiz, hijo = ("sitemapindex", "sitemap") if indice else ("urlset", "url")
    cuerpo = "".join(f"<{hijo}><loc>{u}</loc></{hijo}>" for u in urls)
    return f"<{raiz}>{cuerpo}</{raiz}>".encode()


def _pagina(url):
    parrafo = f"Texto inventado de la nota {url} con palabras suficientes. " * 20
    return f"<html><head><title>{url}</title></head><body><article><p>{parrafo}</p></article></body></html>"


class Sitio:
    """Sitemaps y páginas de mentira; anota lo que se pide."""

    def __init__(self, mapas, fallos=None):
        self.mapas, self.fallos, self.pedidas = mapas, fallos or {}, []

    def bajar(self, url):
        self.pedidas.append(url)
        return self.mapas[url]

    def descargar(self, url):
        self.pedidas.append(url)
        if url in self.fallos:
            raise ErrorDescarga(f"{url}: falló", self.fallos[url])
        return _pagina(url)


def _sitio(fallos=None):
    return Sitio({
        INDICE: _mapa(
            "https://medio.mx/post-sitemap.xml",
            "https://medio.mx/post-sitemap2.xml",
            "https://medio.mx/page-sitemap.xml",
            indice=True,
        ),
        "https://medio.mx/post-sitemap.xml": _mapa("https://medio.mx/n/vieja"),
        "https://medio.mx/post-sitemap2.xml": gzip.compress(
            _mapa("https://medio.mx/n/a", "https://medio.mx/n/b", "https://otro.mx/n/x",
                  "https://medio.mx/contacto/")
        ),
    }, fallos)


FUENTE = Fuente(
    "Medio", "https://medio.mx/feed", archivo=INDICE,
    archivo_incluye=r"/post-sitemap\d*\.xml",
)


def _capturar(almacen, sitio, tmp_path, fuentes=(FUENTE,), **opciones):
    return historico.historico(
        list(fuentes), almacen, {"obscura": sitio.descargar},
        tmp_path / "estado.json", bajar=sitio.bajar, reloj=lambda: AHORA,
        **{"min_libre": 0, **opciones})


def _paginas(sitio):
    return [u for u in sitio.pedidas if not u.endswith(".xml")]


def test_recorre_de_lo_nuevo_a_lo_viejo_y_solo_el_propio_sitio(almacen, tmp_path):
    sitio = _sitio()
    resumen = _capturar(almacen, sitio, tmp_path)
    assert _paginas(sitio) == [
        "https://medio.mx/n/a", "https://medio.mx/n/b", "https://medio.mx/n/vieja"
    ]
    assert resumen.nuevas == 3
    assert "https://medio.mx/page-sitemap.xml" not in sitio.pedidas


def test_lo_del_archivo_no_se_agrupa_ni_se_revisita_y_se_sella(almacen, tmp_path):
    _capturar(almacen, _sitio(), tmp_path)
    ids = [almacen.id_ultima(f"https://medio.mx/{n}") for n in ("n/a", "n/b", "n/vieja")]
    assert almacen.del_archivo(ids) == set(ids)
    assert almacen.sin_vector() == []
    assert almacen.por_revisar(datetime(2027, 1, 2, 12, tzinfo=timezone.utc)) == []
    with almacen.agrupando(False) as notas:
        assert notas == []
    assert almacen.cuantas_sin_sellar() == 0


def test_la_web_pone_primero_lo_capturado_al_publicarse(almacen, tmp_path):
    viva = almacen.guardar(Nota(
        url="https://medio.mx/viva", fuente="Medio", titulo="Viva", texto="texto",
        autor=None, fecha_declarada=None,
        visto_en=datetime(2026, 12, 1, tzinfo=timezone.utc), hash="h",
    ))
    _capturar(almacen, _sitio(), tmp_path, limite=1)
    resultados, total = almacen.pagina()
    assert total == 2
    assert resultados[0].id == viva
    assert almacen.del_archivo([viva]) == set()


def test_se_corta_y_sigue_sin_repetir(almacen, tmp_path):
    primero = _sitio()
    assert _capturar(almacen, primero, tmp_path, limite=1).nuevas == 1
    segundo = _sitio()
    assert _capturar(almacen, segundo, tmp_path).nuevas == 2
    assert _paginas(segundo) == ["https://medio.mx/n/b", "https://medio.mx/n/vieja"]
    tercero = _sitio()
    assert _capturar(almacen, tercero, tmp_path).nuevas == 0
    assert tercero.pedidas == [INDICE, "https://medio.mx/post-sitemap2.xml"]


def test_lo_que_falla_no_se_vuelve_a_pedir(almacen, tmp_path):
    _capturar(almacen, _sitio({"https://medio.mx/n/a": 404}), tmp_path, limite=1)
    segundo = _sitio()
    _capturar(almacen, segundo, tmp_path)
    assert "https://medio.mx/n/a" not in segundo.pedidas


def test_un_429_deja_el_sitio_y_lo_pendiente_queda(almacen, tmp_path):
    sitio = _sitio({"https://medio.mx/n/a": 429})
    assert _capturar(almacen, sitio, tmp_path).nuevas == 0
    assert _paginas(sitio) == ["https://medio.mx/n/a"]
    estado = json.loads((tmp_path / "estado.json").read_text())
    assert estado["saltar"] == []


def test_lo_excluido_no_se_pide(almacen, tmp_path):
    almacen.excluir("https://medio.mx/n/a", AHORA)
    sitio = _sitio()
    _capturar(almacen, sitio, tmp_path)
    assert "https://medio.mx/n/a" not in sitio.pedidas
    assert "medio.mx/n/a" not in (tmp_path / "estado.json").read_text()


def test_para_si_queda_poco_disco(almacen, tmp_path):
    sitio = _sitio()
    resumen = _capturar(almacen, sitio, tmp_path, min_libre=1 << 62)
    assert sitio.pedidas == []
    assert resumen.sin_disco


def test_sin_archivo_declarado_no_hace_nada(almacen, tmp_path):
    sitio = _sitio()
    fuente = Fuente("Otro", "https://otro.mx/feed")
    assert _capturar(almacen, sitio, tmp_path, fuentes=[fuente]).nuevas == 0
    assert sitio.pedidas == []


@pytest.mark.parametrize("urls, orden", [
    (["m/post-sitemap.xml", "m/post-sitemap2.xml", "m/post-sitemap10.xml"], [2, 1, 0]),
    (["m/sitemap3/2017-11-09/?t=xml", "m/sitemap/2027-01-01/?t=xml"], [1, 0]),
    (["m/noticias-201012.xml.gz", "m/noticias-202701.xml.gz"], [1, 0]),
])
def test_orden_de_los_mapas(urls, orden):
    assert historico.mas_nuevos_primero(urls) == [urls[i] for i in orden]


def test_la_web_dice_que_se_capturo_del_archivo(almacen, tmp_path):
    from cotejo.web import vista

    _capturar(almacen, _sitio(), tmp_path, limite=1)
    id = almacen.id_ultima("https://medio.mx/n/a")
    assert vista.nota(almacen, id)["del_archivo"] is True
    assert vista.buscar(almacen, "", None, False, 1)["notas"][0]["del_archivo"] is True


def test_usa_el_servidor_publico_del_medio(almacen, tmp_path):
    fuente = Fuente(
        "Medio", "https://medio.mx/feed", archivo=INDICE,
        archivo_incluye=r"/post-sitemap\d*\.xml", archivo_servidor="www.medio.mx",
    )
    sitio = _sitio()
    _capturar(almacen, sitio, tmp_path, fuentes=[fuente], limite=1)
    assert _paginas(sitio) == ["https://www.medio.mx/n/a"]
