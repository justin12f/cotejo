import copy
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from threading import Barrier

import pytest

from cotejo import sello
from cotejo.almacen import abrir
from cotejo.almacen.sqlite import AlmacenSQLite
from cotejo.modelos import Nota
from cotejo.sello import (
    CadenaRota, SinPrueba, camino, comprobar, hoja, leer_prueba, prueba, raiz, sellar, verificar,
)

AHORA = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)

# Árbol de prueba de Certificate Transparency (RFC 6962): datos de las hojas y
# raíz de las primeras 0, 1, 2... hojas.
DATOS = ["", "00", "10", "2021", "3031", "40414243", "5051525354555657",
         "606162636465666768696a6b6c6d6e6f"]
RAICES = [
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "6e340b9cffb37a989ca544e6bb780a2c78901d3fb33738768511a30617afa01d",
    "fac54203e7cc696cf0dfcb42c92a1d9dbaf70ad9e621f4bd8d98662f00e3c125",
    "aeb6bcfe274b70a14fb067a5e5578264db0fa9b51af5e0ba159158f329e06e77",
    "d37ee418976dd95753c1c73862b9398fa2a2cf9b4ff0fdfe8b30cd95209614b7",
    "4e3bbb1f7b478dcfe71fb631631519a3bca12c9aefca1612bfce4c13a86264d4",
    "76e67dadbcdf1e10e1b74ddc608abd2f98dfb16fbce75277b5232a127f2087ef",
    "ddb89be403809e325750d3d263cd78929c2942b7942a34b77e122c9594a74c8c",
    "5dc9da79a70659a9ad559cb701ded9a2ab9d823aad2f4960cfe370eff4604328",
]
HOJAS = [hashlib.sha256(b"\0" + bytes.fromhex(d)).digest() for d in DATOS]


def nota(ruta="a", **cambios):
    datos = dict(
        url=f"https://ejemplo.mx/{ruta}",
        fuente="Medio «uno»",
        titulo=f"Título\x1b {ruta} 🗞",
        texto=f"Texto  de la nota\n{ruta}: ñandú",
        autor=None,
        fecha_declarada=datetime(2026, 12, 31, 8, 0, tzinfo=timezone(timedelta(hours=-6))),
        visto_en=AHORA.replace(microsecond=120000),
        hash=f"h{ruta}",
    )
    datos.update(cambios)
    return Nota(**datos)


def llenar(almacen, *rutas):
    return [almacen.guardar(nota(r)) for r in rutas]


def a_mano(almacen, *ordenes):
    """Cambia la base por fuera de Cotejo."""
    for orden in ordenes:
        almacen._db.execute(orden)
    almacen._db.commit()


# --- El árbol


@pytest.mark.parametrize("n", range(9))
def test_raices_de_rfc_6962(n):
    assert raiz(HOJAS[:n]).hex() == RAICES[n]


def test_caminos_de_rfc_6962():
    assert [h.hex() for h in camino(HOJAS, 0)] == [
        "96a296d224f285c67bee93c30f8a309157f0daa35dc5b87e410b78630a09cfc7",
        "5f083f0a1a33ca076a95279832580db3e0ef4584bdff1f54c8a360f50de3031e",
        "6b47aaf29ee3c2af9af889bc1fb9254dabd31177f16232dd6aab035ca39bf6e4",
    ]
    assert camino(HOJAS[:3], 2) == [raiz(HOJAS[:2])]
    assert camino(HOJAS[:1], 0) == []


@pytest.mark.parametrize("n", range(1, 10))
def test_los_caminos_llegan_a_la_raiz(n):
    hojas = [hashlib.sha256(bytes([i])).digest() for i in range(n)]
    for i in range(n):
        pasos = camino(hojas, i)
        assert sello._raiz_desde(hojas[i], i, n, pasos) == raiz(hojas)
        # Ni otra posición, ni un paso de más o de menos.
        assert sello._raiz_desde(hojas[i], i, n, pasos + [hojas[0]]) is None
        if pasos:
            assert sello._raiz_desde(hojas[i], i, n, pasos[:-1]) is None
        for j in set(range(n)) - {i}:
            assert sello._raiz_desde(hojas[i], j, n, pasos) != raiz(hojas)


@pytest.mark.parametrize("i", [-1, 3])
def test_camino_de_una_hoja_que_no_esta(i):
    with pytest.raises(IndexError):
        camino(HOJAS[:3], i)


# --- La hoja


def test_la_hoja_es_el_json_canonico():
    texto = hashlib.sha256("Texto  de la nota\na: ñandú".encode()).hexdigest()
    canonico = (
        '{"fecha_declarada":"2026-12-31T14:00:00.000000+00:00",'
        '"fuente":"Medio «uno»",'
        f'"texto_sha256":"{texto}",'
        '"titulo":"Título\\u001b a 🗞",'
        '"url":"https://ejemplo.mx/a",'
        '"visto_en":"2027-01-01T12:00:00.120000+00:00"}'
    )
    assert hoja(nota()) == hashlib.sha256(b"\0" + canonico.encode()).digest()


def test_la_hoja_no_depende_de_la_zona_ni_de_la_columna_hash():
    zona = timezone(timedelta(hours=9))
    misma = nota(
        visto_en=nota().visto_en.astimezone(zona),
        fecha_declarada=nota().fecha_declarada.astimezone(zona),
        hash="otro",
    )
    assert hoja(misma) == hoja(nota())


@pytest.mark.parametrize("cambio", [
    {"url": "x"}, {"fuente": "x"}, {"titulo": "x"}, {"texto": "x"},
    {"fecha_declarada": None}, {"fecha_declarada": date(2026, 12, 31)},
    {"visto_en": AHORA},
])
def test_cada_dato_cambia_la_hoja(cambio):
    assert hoja(nota(**cambio)) != hoja(nota())


def test_un_dia_no_es_su_medianoche():
    dia = date(2026, 12, 31)
    medianoche = datetime(2026, 12, 31, tzinfo=timezone.utc)
    assert hoja(nota(fecha_declarada=dia)) != hoja(nota(fecha_declarada=medianoche))


@pytest.mark.parametrize("declarada", [
    None, date(2026, 12, 31), nota().fecha_declarada, datetime(2026, 12, 31, 8, 30),
])
def test_misma_hoja_guardada_y_al_reabrir(destino, declarada):
    original = nota(fecha_declarada=declarada)
    almacen = abrir(destino)
    almacen.guardar(original)
    sellar(almacen)
    almacen.cerrar()

    almacen = abrir(destino)
    [guardada] = almacen.hojas()
    assert guardada.hoja == hoja(original).hex()
    assert verificar(almacen).integro
    almacen.cerrar()


# --- Sellar


def test_sellar_encadena_lotes_y_no_repite(almacen):
    a, b, c = llenar(almacen, "a", "b", "c")
    uno = sellar(almacen).lote
    assert sellar(almacen).lote is None
    [d] = llenar(almacen, "d")
    dos = sellar(almacen).lote

    assert almacen.lotes() == [uno, dos]
    assert (uno.lote, uno.anterior, uno.hojas) == (1, None, 3)
    assert (dos.lote, dos.anterior, dos.hojas) == (2, uno.hash, 1)
    assert uno.raiz == raiz([hoja(nota(r)) for r in "abc"]).hex()
    assert [(h.id, h.lote, h.posicion) for h in almacen.hojas()] == [
        (a, 1, 0), (b, 1, 1), (c, 1, 2), (d, 2, 0),
    ]
    revision = verificar(almacen)
    assert revision.integro
    assert (revision.lotes, revision.notas, revision.sin_sellar) == (2, 4, 0)
    assert revision.ultimo == dos.hash


def test_sellar_sin_notas(almacen):
    assert sellar(almacen).lote is None
    revision = verificar(almacen)
    assert revision.integro and revision.ultimo is None


def test_sellar_calcula_el_mismo_lote_en_cualquier_base(almacen, tmp_path, monkeypatch):
    class Fijo(datetime):
        @classmethod
        def now(cls, tz=None):
            return AHORA

    monkeypatch.setattr(sello, "datetime", Fijo)
    otro = AlmacenSQLite(tmp_path / "otro.db")
    for alm in (almacen, otro):
        llenar(alm, "a", "b", "c")
    assert sellar(almacen) == sellar(otro)
    otro.cerrar()


def test_dos_sellando_a_la_vez_no_repiten_hojas(destino):
    almacen = abrir(destino)
    ids = llenar(almacen, *map(str, range(30)))
    hilos = 4
    salida = Barrier(hilos, timeout=30)

    def correr(_):
        otro = abrir(destino)
        try:
            salida.wait()
            return sellar(otro).lote
        finally:
            otro.cerrar()

    with ThreadPoolExecutor(hilos) as grupo:
        lotes = list(grupo.map(correr, range(hilos)))

    assert sum(lote is not None for lote in lotes) == 1
    assert [h.id for h in almacen.hojas()] == ids
    assert verificar(almacen).integro
    almacen.cerrar()


def test_si_sellar_falla_no_queda_nada(almacen, monkeypatch):
    llenar(almacen, "a")
    agregar = almacen.agregar_lote

    def fallar(*args):
        agregar(*args)
        raise RuntimeError("fallo")

    monkeypatch.setattr(almacen, "agregar_lote", fallar)
    with pytest.raises(RuntimeError):
        sellar(almacen)
    assert almacen.lotes() == [] and list(almacen.hojas()) == []


def test_una_base_de_la_capa_2_sigue_abriendo(destino):
    almacen = abrir(destino)
    llenar(almacen, "a")
    a_mano(almacen, "DROP TABLE hojas", "DROP TABLE lotes")
    almacen.cerrar()

    almacen = abrir(destino)
    assert sellar(almacen).lote.hojas == 1
    almacen.cerrar()


def test_una_nota_nueva_no_hereda_el_id_de_una_sellada_y_borrada(almacen):
    _, b = llenar(almacen, "a", "b")
    sellar(almacen)
    a_mano(almacen, f"DELETE FROM notas WHERE id = {b}")
    [c] = llenar(almacen, "c")
    assert c > b
    assert sellar(almacen).lote.hojas == 1
    assert verificar(almacen).borradas == [b]


# --- Verificar


@pytest.mark.parametrize("cambio", [
    "url = 'x'", "fuente = 'x'", "titulo = 'x'", "texto = texto || '.'",
    "fecha_declarada = NULL", "fecha_declarada = '2026-12-31'",
    "fecha_declarada = 'no es fecha'", "visto_en = '2026-01-01T00:00:00+00:00'",
])
def test_una_nota_alterada_se_detecta_con_su_id(almacen, cambio):
    _, b, _ = llenar(almacen, "a", "b", "c")
    sellar(almacen)
    a_mano(almacen, f"UPDATE notas SET {cambio} WHERE id = {b}")

    revision = verificar(almacen)

    assert not revision.integro
    assert (revision.alteradas, revision.borradas, revision.fallos) == ([b], [], [])


def test_un_texto_que_ya_no_es_utf8_cuenta_como_alterada(tmp_path):
    almacen = AlmacenSQLite(tmp_path / "s.db")
    a, b = llenar(almacen, "a", "b")
    sellar(almacen)
    a_mano(almacen, f"UPDATE notas SET texto = CAST(x'ff41' AS TEXT) WHERE id = {a}",
           f"UPDATE notas SET texto = x'41' WHERE id = {b}")
    assert verificar(almacen).alteradas == [a, b]
    almacen.cerrar()


def test_una_nota_borrada_se_detecta_con_su_id(almacen):
    a, b, c = llenar(almacen, "a", "b", "c")
    sellar(almacen)
    a_mano(almacen, f"DELETE FROM notas WHERE id IN ({a}, {c})")

    revision = verificar(almacen)

    assert not revision.integro
    assert (revision.alteradas, revision.borradas, revision.fallos) == ([], [a, c], [])


def test_lo_que_no_se_sella_no_la_altera(almacen):
    a, b = llenar(almacen, "a", "b")
    sellar(almacen)
    almacen.guardar_vector(a, [1.0, 0.0])
    almacen.enlazar(b, a, "copia", 1.0)
    almacen.guardar(nota("a", texto="Otra versión", hash="h2"))

    revision = verificar(almacen)

    assert revision.integro and revision.sin_sellar == 1


CERO = "0" * 64


@pytest.mark.parametrize("ordenes, lotes", [
    ([f"UPDATE lotes SET raiz = '{CERO}' WHERE lote = 2"], {2}),
    ([f"UPDATE lotes SET hash = '{CERO}' WHERE lote = 1"], {1, 2}),
    ([f"UPDATE lotes SET anterior = '{CERO}' WHERE lote = 2"], {2}),
    (["UPDATE lotes SET anterior = NULL WHERE lote = 2"], {2}),
    (["UPDATE lotes SET sellado_en = '2020-01-01T00:00:00.000000+00:00'"
      " WHERE lote = 3"], {3}),
    (["UPDATE lotes SET hojas = 9 WHERE lote = 3"], {3}),
    (["DELETE FROM hojas WHERE lote = 2", "DELETE FROM lotes WHERE lote = 2"], {3}),
    (["DELETE FROM hojas WHERE lote = 2 AND posicion = 1"], {2}),
    (["DELETE FROM hojas WHERE lote = 2"], {2}),
    (["DELETE FROM lotes WHERE lote = 3"], {3}),
    # Dos hojas cambiadas de lugar.
    (["UPDATE hojas SET posicion = 9 WHERE lote = 2 AND posicion = 0",
      "UPDATE hojas SET posicion = 0 WHERE lote = 2 AND posicion = 1",
      "UPDATE hojas SET posicion = 1 WHERE lote = 2 AND posicion = 9"], {2}),
    # Dos lotes cambiados de lugar, con sus hojas.
    (["UPDATE lotes SET lote = 9 WHERE lote = 1",
      "UPDATE lotes SET lote = 1 WHERE lote = 2",
      "UPDATE lotes SET lote = 2 WHERE lote = 9",
      "UPDATE hojas SET lote = 9 WHERE lote = 1",
      "UPDATE hojas SET lote = 1 WHERE lote = 2",
      "UPDATE hojas SET lote = 2 WHERE lote = 9"], {1, 2, 3}),
])
def test_un_lote_alterado_o_movido_se_detecta(almacen, ordenes, lotes):
    for rutas in ("ab", "cd", "ef"):
        llenar(almacen, *rutas)
        sellar(almacen)
    a_mano(almacen, *ordenes)

    revision = verificar(almacen)

    assert not revision.integro
    assert {lote for lote, _ in revision.fallos} == lotes
    assert revision.alteradas == revision.borradas == []


def test_alterar_la_nota_y_su_hoja_delata_al_lote(almacen):
    a, _ = llenar(almacen, "a", "b")
    sellar(almacen)
    nueva = hoja(nota("a", titulo="x")).hex()
    a_mano(almacen, f"UPDATE notas SET titulo = 'x' WHERE id = {a}",
           f"UPDATE hojas SET hoja = '{nueva}' WHERE id = {a}")
    revision = verificar(almacen)
    assert [lote for lote, _ in revision.fallos] == [1]


def test_una_hoja_ilegible_no_tumba_la_verificacion(almacen):
    a, _ = llenar(almacen, "a", "b")
    sellar(almacen)
    a_mano(almacen, f"UPDATE hojas SET hoja = 'zz' WHERE id = {a}")
    revision = verificar(almacen)
    assert revision.alteradas == [a]
    assert [lote for lote, _ in revision.fallos] == [1]


def test_un_lote_que_falta_se_nombra(almacen):
    for ruta in "abc":
        llenar(almacen, ruta)
        sellar(almacen)
    a_mano(almacen, "DELETE FROM hojas WHERE lote = 2", "DELETE FROM lotes WHERE lote = 2")
    assert any("lote 2" in fallo for _, fallo in verificar(almacen).fallos)


def rehacer_desde(almacen, lote):
    """Lo que puede hacer quien controla la base, sin dejar rastro en ella."""
    a_mano(almacen, f"DELETE FROM hojas WHERE lote >= {lote}",
           f"DELETE FROM lotes WHERE lote >= {lote}")
    sellar(almacen)


@pytest.mark.parametrize("desde", [1, 2, 3])
def test_limite_rehacer_desde_un_lote_solo_lo_delata_un_hash_de_fuera(almacen, desde):
    ids, hashes = [], []
    for ruta in "abc":
        ids += llenar(almacen, ruta)
        hashes.append(sellar(almacen).lote.hash)
    a_mano(almacen, f"UPDATE notas SET titulo = 'x' WHERE id = {ids[desde - 1]}")
    assert not verificar(almacen).integro

    rehacer_desde(almacen, desde)

    revision = verificar(almacen)
    assert revision.integro  # el límite: por dentro no se nota
    assert [revision.lote_con(h) for h in hashes] == [
        n if n < desde else None for n in (1, 2, 3)
    ]


def test_un_hash_solo_se_confirma_en_una_cadena_intacta(almacen):
    hashes = []
    for ruta in "ab":
        llenar(almacen, ruta)
        hashes.append(sellar(almacen).lote.hash)
    assert [verificar(almacen).lote_con(h) for h in hashes] == [1, 2]
    assert verificar(almacen).lote_con(CERO) is None
    a_mano(almacen, f"UPDATE lotes SET raiz = '{CERO}' WHERE lote = 2")
    assert verificar(almacen).lote_con(hashes[0]) is None


@pytest.mark.parametrize("orden", [
    "DELETE FROM lotes WHERE lote = 2", "DELETE FROM lotes",
    f"UPDATE lotes SET hash = '{CERO}' WHERE lote = 1",
    "DELETE FROM hojas WHERE lote = 1",
])
@pytest.mark.parametrize("hay_nuevas", [True, False])
def test_no_se_alarga_una_cadena_rota(almacen, orden, hay_nuevas):
    for ruta in "ab":
        llenar(almacen, ruta)
        sellar(almacen)
    if hay_nuevas:
        llenar(almacen, "c")
    a_mano(almacen, orden)
    antes = almacen.lotes(), list(almacen.hojas())

    with pytest.raises(CadenaRota, match="lote"):
        sellar(almacen)

    assert (almacen.lotes(), list(almacen.hojas())) == antes


def test_borrar_una_nota_no_impide_seguir_sellando(almacen):
    a, _ = llenar(almacen, "a", "b")
    sellar(almacen)
    a_mano(almacen, f"DELETE FROM notas WHERE id = {a}")
    llenar(almacen, "c")
    assert sellar(almacen).lote.lote == 2


FUERA_DE_RANGO = ["infinity", "-infinity", "20000-01-01 00:00:00+00",
                  "0044-01-01 00:00:00+00 BC", "0001-01-01 00:00:00+00"]


@pytest.mark.parametrize("fecha", FUERA_DE_RANGO)
def test_un_visto_en_fuera_de_rango_no_tumba_nada(almacen, fecha):
    a, _ = llenar(almacen, "a", "b")
    sellar(almacen)
    a_mano(almacen, f"UPDATE notas SET visto_en = '{fecha}' WHERE id = {a}")
    assert verificar(almacen).alteradas == [a]
    with pytest.raises(SinPrueba, match=f"#{a} .*alterada"):
        prueba(almacen, a)


@pytest.mark.parametrize("fecha", FUERA_DE_RANGO[:4])
def test_sellar_dice_que_notas_no_pudo_leer(almacen, fecha):
    a, b = llenar(almacen, "a", "b")
    a_mano(almacen, f"UPDATE notas SET visto_en = '{fecha}' WHERE id = {a}")
    sellado = sellar(almacen)
    assert sellado.ilegibles == [a]
    assert [h.id for h in almacen.hojas()] == [b]
    assert sellar(almacen).ilegibles == [a]
    assert verificar(almacen).sin_sellar == 1


# --- La prueba


@pytest.mark.parametrize("n", range(1, 10))
def test_cada_nota_tiene_su_prueba(tmp_path, n):
    almacen = AlmacenSQLite(tmp_path / "s.db")
    ids = llenar(almacen, *map(str, range(n)))
    lote = sellar(almacen).lote
    for id in ids:
        datos = json.loads(json.dumps(prueba(almacen, id)))
        assert comprobar(datos)
        assert datos["lote"]["hash"] == lote.hash
    almacen.cerrar()


def test_la_prueba_dice_que_demuestra_y_no_lleva_el_texto(almacen):
    llenar(almacen, "a")
    [b] = llenar(almacen, "b")
    sellar(almacen)
    datos = prueba(almacen, b)

    assert datos["nota"]["url"] == "https://ejemplo.mx/b"
    assert datos["nota"]["texto_sha256"] == hashlib.sha256(
        nota("b").texto.encode()).hexdigest()
    assert "ñandú" not in json.dumps(datos, ensure_ascii=False)
    for dicho in ("lote", "No demuestra las fechas", "fuera"):
        assert dicho in datos["alcance"]


def test_sin_prueba_se_dice_por_que(almacen):
    a, b = llenar(almacen, "a", "b")
    with pytest.raises(SinPrueba, match="sin sellar"):
        prueba(almacen, a)
    sellar(almacen)
    with pytest.raises(SinPrueba, match="no existe"):
        prueba(almacen, 999)
    a_mano(almacen, f"UPDATE notas SET texto = 'x' WHERE id = {a}")
    with pytest.raises(SinPrueba, match="alterad"):
        prueba(almacen, a)
    a_mano(almacen, f"UPDATE notas SET fecha_declarada = 'x' WHERE id = {a}")
    with pytest.raises(SinPrueba, match="alterad"):
        prueba(almacen, a)
    a_mano(almacen, f"DELETE FROM notas WHERE id = {a}")
    with pytest.raises(SinPrueba, match="borrad"):
        prueba(almacen, a)
    a_mano(almacen, f"UPDATE lotes SET raiz = '{CERO}'")
    with pytest.raises(SinPrueba, match="lote"):
        prueba(almacen, b)


@pytest.fixture
def buena(tmp_path):
    almacen = AlmacenSQLite(tmp_path / "s.db")
    llenar(almacen, "z")
    sellar(almacen)
    ids = llenar(almacen, *"abcde")
    sellar(almacen)
    datos = prueba(almacen, ids[2])
    almacen.cerrar()
    return datos


def rutas(valor, previa=()):
    """Cada lugar de la prueba donde hay un dato suelto."""
    if isinstance(valor, dict):
        pares = valor.items()
    elif isinstance(valor, list):
        pares = enumerate(valor)
    else:
        return [previa]
    return [r for clave, v in pares for r in rutas(v, (*previa, clave))]


def test_cualquier_dato_manipulado_invalida_la_prueba(buena):
    assert comprobar(buena)
    lugares = rutas(buena)
    assert len(lugares) >= 17
    for ruta in lugares:
        for falso in (None, True, 1, 0, -1, 10**30, 1.0, "", "x", CERO, "\ud800", [], {}):
            mala = copy.deepcopy(buena)
            sitio = mala
            for clave in ruta[:-1]:
                sitio = sitio[clave]
            if type(sitio[ruta[-1]]) is type(falso) and sitio[ruta[-1]] == falso:
                continue
            sitio[ruta[-1]] = falso
            assert comprobar(mala) is False, (ruta, falso)


def test_claves_de_mas_o_de_menos_invalidan(buena):
    for donde in ((), ("nota",), ("lote",)):
        sitio = buena
        for clave in donde:
            sitio = sitio[clave]
        for clave in list(sitio):
            guardado = sitio.pop(clave)
            assert comprobar(buena) is False
            sitio[clave] = guardado
        sitio["extra"] = "x"
        assert comprobar(buena) is False
        del sitio["extra"]
    assert comprobar(buena)


def test_el_hexadecimal_tiene_una_sola_escritura(buena):
    buena["camino"][0] = buena["camino"][0].upper() + " "
    assert comprobar(buena) is False


@pytest.mark.parametrize("valor", [None, [], "x", 1, {}, {"nota": {}}])
def test_lo_que_no_es_una_prueba_no_es_valido(valor):
    assert comprobar(valor) is False


@pytest.mark.parametrize("contenido", [
    b"", b"{", b"\xff\xfe", b"[" * 200_000, b'{"a": 1, "a": 2}', b"9" * 5000,
])
def test_un_archivo_mal_formado_da_un_error_claro(tmp_path, contenido):
    archivo = tmp_path / "p.json"
    archivo.write_bytes(contenido)
    with pytest.raises(ValueError):
        leer_prueba(archivo)


def fabricar(nota=None, lote=None):
    """Una prueba coherente de una sola hoja, con los datos que se quieran."""
    datos = sello._datos(globals()["nota"]()) | (nota or {})
    lote = {
        "lote": 1, "anterior": None, "raiz": sello._hoja(datos).hex(), "hojas": 1,
        "sellado_en": "2027-01-01T12:00:00.000000+00:00",
    } | (lote or {})
    return {
        "formato": sello.FORMATO, "alcance": sello.ALCANCE, "nota": datos,
        "posicion": 0, "camino": [], "lote": lote | {"hash": sello._hash_lote(lote)},
    }


@pytest.mark.parametrize("declarada", [
    None, "2026-12-31", "2026-12-31T08:30:00", "2026-12-31T14:00:00.000000+00:00",
])
def test_fechas_canonicas(declarada):
    assert comprobar(fabricar({"fecha_declarada": declarada}))


@pytest.mark.parametrize("mala", [
    "", "ayer", "2026-12-31T14:00:00+00:00", "2026-12-31T14:00:00.000000Z",
    "2026-12-31T08:00:00.000000-06:00", "20261231", "2026-12-31 14:00:00",
    "0001-01-01T00:00:00.000000+14:00",
])
def test_una_fecha_escrita_de_otro_modo_invalida(mala):
    assert not comprobar(fabricar({"fecha_declarada": mala}))
    assert not comprobar(fabricar({"visto_en": mala}))
    assert not comprobar(fabricar(lote={"sellado_en": mala}))


def test_visto_en_y_sellado_en_llevan_hora_y_zona():
    for corta in ("2026-12-31", "2026-12-31T08:30:00"):
        assert not comprobar(fabricar({"visto_en": corta}))
        assert not comprobar(fabricar(lote={"sellado_en": corta}))
