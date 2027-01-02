"""Anclaje fuera del archivo. Nada sale de esta máquina: el calendario es de mentira."""

import hashlib
import socket
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("opentimestamps")

from opentimestamps.core.notary import BitcoinBlockHeaderAttestation, PendingAttestation
from opentimestamps.core.op import OpAppend, OpSHA256
from opentimestamps.core.serialize import (
    BytesDeserializationContext, BytesSerializationContext,
)
from opentimestamps.core.timestamp import DetachedTimestampFile, Timestamp

from cotejo import anclaje, cli
from cotejo.almacen import abrir
from cotejo.almacen.base import Recibo
from cotejo.sello import CadenaRota, sellar
from test_sello import a_mano, llenar

ALTURA = 900123
HORA = 1_800_000_000  # 2027-01-15 08:00:00 UTC
GENESIS = bytes.fromhex(
    "0100000000000000000000000000000000000000000000000000000000000000"
    "000000003ba3edfd7a7b12b27ac72c3e67768f617fc81bc3888a51323a9fb8aa"
    "4b1e5e4a29ab5f49ffff001d1dac2b7c"
)


@pytest.fixture(autouse=True)
def solo_local(monkeypatch):
    """Si algo intentara salir de la máquina, la prueba falla."""
    conectar = socket.socket.connect

    def connect(self, direccion):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            assert direccion[0] in ("127.0.0.1", "::1"), direccion
        return conectar(self, direccion)

    monkeypatch.setattr(socket.socket, "connect", connect)


class Calendario:
    """Calendario OpenTimestamps de mentira, en 127.0.0.1."""

    def __init__(self):
        self.recibidos = []  # lo que se le publicó
        self.consultas = 0
        self.confirmado = False
        self.responder = None  # bytes que da en vez de un recibo
        calendario = self

        class Atiende(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _dar(self, estado, cuerpo):
                self.send_response(estado)
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)

            def do_POST(self):
                digesto = self.rfile.read(int(self.headers["Content-Length"]))
                calendario.recibidos.append(digesto)
                sello = Timestamp(digesto)
                sello.ops.add(OpAppend(b"x")).ops.add(OpSHA256()).attestations.add(
                    PendingAttestation(calendario.url)
                )
                self._dar(200, calendario.responder or calendario.bytes(sello))

            def do_GET(self):
                calendario.consultas += 1
                if not calendario.confirmado:
                    return self._dar(404, b"Pending confirmation")
                sello = Timestamp(bytes.fromhex(self.path.rpartition("/")[2]))
                raiz = sello.ops.add(OpAppend(b"bloque")).ops.add(OpSHA256())
                raiz.attestations.add(BitcoinBlockHeaderAttestation(ALTURA))
                self._dar(200, calendario.bytes(sello))

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), Atiende)
        self.url = f"http://127.0.0.1:{self.servidor.server_port}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    @staticmethod
    def bytes(sello):
        ctx = BytesSerializationContext()
        sello.serialize(ctx)
        return ctx.getbytes()

    def cerrar(self):
        self.servidor.shutdown()
        self.servidor.server_close()


@pytest.fixture
def calendarios():
    abiertos = [Calendario(), Calendario()]
    yield abiertos
    for calendario in abiertos:
        calendario.cerrar()


@pytest.fixture
def calendario(calendarios):
    return calendarios[0]


def minar(raiz, hora=HORA, bits=0x207FFFFF):
    """Cabecera con esa raíz y una prueba de trabajo de juguete."""
    nonce = 0
    while True:
        cabecera = (struct.pack("<I", 4) + bytes(32) + raiz
                    + struct.pack("<III", hora, bits, nonce))
        doble = hashlib.sha256(hashlib.sha256(cabecera).digest()).digest()
        if int.from_bytes(doble, "little") < 2**254:
            return cabecera
        nonce += 1


@pytest.fixture
def facil(monkeypatch):
    monkeypatch.setattr(anclaje, "DIFICULTAD_MINIMA", 0)


def leer(recibo):
    return DetachedTimestampFile.deserialize(BytesDeserializationContext(recibo))


def anclar(almacen, *calendarios):
    return anclaje.anclar(almacen, [c.url for c in calendarios], confirmado=True)


def confirmada(almacen, calendario):
    """Ancla, completa y da la cabecera del bloque."""
    anclar(almacen, calendario)
    calendario.confirmado = True
    anclaje.completar(almacen, [calendario.url])
    (bloque, *_), = [r.bloques for r in anclaje.revisar(almacen).recibos][:1]
    return minar(bytes.fromhex(bloque.raiz)[::-1])


# --- Almacén


def test_recibos_se_guardan_y_se_reemplazan_por_hash(almacen):
    assert almacen.recibos() == []
    b = Recibo("bb", 2, b"\x00\xff", "2027-01-01T00:00:00+00:00")
    almacen.guardar_recibo(b)
    almacen.guardar_recibo(Recibo("aa", 1, b"uno", "t"))
    almacen.guardar_recibo(Recibo("bb", 2, b"mejor", "otro"))

    # La fecha de envío es la primera.
    assert almacen.recibos() == [
        Recibo("aa", 1, b"uno", "t"),
        Recibo("bb", 2, b"mejor", "2027-01-01T00:00:00+00:00"),
    ]


def test_los_recibos_sobreviven_a_reabrir(destino):
    almacen = abrir(destino)
    almacen.guardar_recibo(Recibo("aa", 1, b"uno", "t"))
    almacen.cerrar()
    almacen = abrir(destino)
    assert len(almacen.recibos()) == 1
    almacen.cerrar()


# --- Anclar


@pytest.mark.parametrize("valor", [False, None, 1, "sí"])
def test_sin_confirmar_no_se_manda_nada(almacen, calendario, valor):
    llenar(almacen, "a")
    sellar(almacen)
    with pytest.raises(anclaje.SinConfirmar):
        anclaje.anclar(almacen, [calendario.url], confirmado=valor)
    assert calendario.recibidos == [] and almacen.recibos() == []


def test_un_solo_envio_ancla_todos_los_lotes(almacen, calendario):
    lotes = []
    for ruta in "abc":
        llenar(almacen, ruta)
        lotes.append(sellar(almacen).lote)

    hecho = anclar(almacen, calendario)

    assert hecho.lotes == lotes and hecho.aceptaron == [calendario.url]
    assert len(calendario.recibidos) == 1
    # El calendario no ve el hash de ningún lote.
    assert calendario.recibidos[0].hex() not in {x.hash for x in lotes}
    recibos = almacen.recibos()
    assert [r.hash for r in recibos] == [x.hash for x in lotes]
    for recibo in recibos:
        archivo = leer(recibo.recibo)
        assert archivo.file_digest.hex() == recibo.hash
        assert len(list(archivo.timestamp.all_attestations())) == 1


def test_no_se_vuelve_a_mandar_lo_anclado(almacen, calendario):
    llenar(almacen, "a")
    sellar(almacen)
    anclar(almacen, calendario)
    assert anclar(almacen, calendario).lotes == []
    assert len(calendario.recibidos) == 1

    llenar(almacen, "b")
    nuevo = sellar(almacen).lote
    assert anclar(almacen, calendario).lotes == [nuevo]


def test_con_un_calendario_caido_vale_el_otro(almacen, calendarios):
    llenar(almacen, "a")
    sellar(almacen)
    caido, vivo = calendarios
    caido.responder = b"no es un recibo"
    hecho = anclar(almacen, caido, vivo)
    assert hecho.aceptaron == [vivo.url]
    assert [url for url, _ in hecho.fallos] == [caido.url]
    assert len(almacen.recibos()) == 1


def test_si_fallan_todos_no_queda_recibo(almacen, calendario):
    llenar(almacen, "a")
    sellar(almacen)
    calendario.responder = b"\x00"
    hecho = anclar(almacen, calendario)
    assert hecho.aceptaron == [] and almacen.recibos() == []


def test_una_respuesta_demasiado_honda_no_se_guarda(almacen, calendario):
    llenar(almacen, "a")
    sellar(almacen)
    sello = punta = Timestamp(b"x")
    for _ in range(200):
        punta = punta.ops.add(OpSHA256())
    punta.attestations.add(PendingAttestation(calendario.url))
    calendario.responder = calendario.bytes(sello)
    assert anclar(almacen, calendario).aceptaron == []


def test_lo_ya_aceptado_queda_aunque_se_interrumpa(almacen, calendarios, monkeypatch):
    llenar(almacen, "a")
    sellar(almacen)
    enviar = anclaje.RemoteCalendar.submit

    def submit(self, digesto, timeout=None):
        if calendarios[1].url in self.url:
            raise KeyboardInterrupt
        return enviar(self, digesto, timeout)

    monkeypatch.setattr(anclaje.RemoteCalendar, "submit", submit)
    with pytest.raises(KeyboardInterrupt):
        anclar(almacen, *calendarios)
    assert len(almacen.recibos()) == 1


def test_no_se_ancla_una_cadena_rota(almacen, calendario):
    llenar(almacen, "a")
    sellar(almacen)
    a_mano(almacen, "UPDATE lotes SET raiz = 'x'")
    with pytest.raises(CadenaRota):
        anclar(almacen, calendario)
    assert calendario.recibidos == []


@pytest.mark.parametrize("url", [
    "", "ejemplo.mx", "ftp://ejemplo.mx", "http://ejemplo.mx", "file:///etc/passwd",
    "https://u:p@ejemplo.mx", "https://ejemplo.mx/?a=1", "https://", "https://a:x",
])
def test_calendarios_que_no_se_admiten(almacen, url):
    with pytest.raises(ValueError):
        anclaje.anclar(almacen, [url], confirmado=True)


def test_sin_calendario_no_hay_uno_por_omision(almacen):
    llenar(almacen, "a")
    sellar(almacen)
    with pytest.raises(ValueError):
        anclaje.anclar(almacen, [], confirmado=True)


# --- Completar


def test_completar_trae_el_bloque(almacen, calendario):
    for ruta in "ab":
        llenar(almacen, ruta)
        sellar(almacen)
    anclar(almacen, calendario)
    assert anclaje.completar(almacen, [calendario.url]).completados == 0
    assert all(r.pendientes and not r.bloques
               for r in anclaje.revisar(almacen).recibos)

    calendario.confirmado = True
    calendario.consultas = 0
    assert anclaje.completar(almacen, [calendario.url]).completados == 2
    assert calendario.consultas == 1  # los dos comparten el compromiso
    for recibo in anclaje.revisar(almacen).recibos:
        assert [b.altura for b in recibo.bloques] == [ALTURA]
        assert recibo.pendientes == []
    assert anclaje.completar(almacen, [calendario.url]).completados == 0
    assert calendario.consultas == 1
    assert len(calendario.recibidos) == 1  # no publica nada


def test_completar_solo_pregunta_a_calendarios_conocidos(almacen, calendario):
    llenar(almacen, "a")
    sellar(almacen)
    anclar(almacen, calendario)
    hecho = anclaje.completar(almacen)
    assert calendario.consultas == 0
    assert [url for url, _ in hecho.fallos] == [calendario.url]


# --- Revisar


def test_una_cabecera_confirma_la_fecha(almacen, calendario, facil):
    llenar(almacen, "a")
    sellar(almacen)
    cabecera = confirmada(almacen, calendario)

    (bloque,) = anclaje.revisar(almacen, [cabecera]).recibos[0].bloques
    assert bloque.hora.isoformat() == "2027-01-15T08:00:00+00:00"
    doble = hashlib.sha256(hashlib.sha256(cabecera).digest()).digest()
    assert bloque.hash == doble[::-1].hex()
    # Sin la cabecera no se da por confirmada.
    assert anclaje.revisar(almacen).recibos[0].bloques[0].hora is None


def test_una_cabecera_barata_de_falsificar_no_vale(almacen, calendario):
    llenar(almacen, "a")
    sellar(almacen)
    cabecera = confirmada(almacen, calendario)
    with pytest.raises(anclaje.CabeceraInvalida, match="trabajo"):
        anclaje.revisar(almacen, [cabecera])


def test_cabecera_real_de_bitcoin(facil):
    """El bloque 0, que se conoce sin preguntar a nadie."""
    leida = anclaje.leer_cabecera(GENESIS)
    assert leida.hash == (
        "000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f")
    assert leida.hora.isoformat() == "2009-01-03T18:15:05+00:00"
    with pytest.raises(anclaje.CabeceraInvalida):
        anclaje.leer_cabecera(GENESIS[:-1] + b"\x00")
    with pytest.raises(anclaje.CabeceraInvalida):
        anclaje.leer_cabecera(GENESIS[:-1])


@pytest.mark.parametrize("bits", [0, 0x01000000, 0x04800001, 0xFFFFFFFF])
def test_cabecera_con_un_objetivo_imposible(facil, bits):
    with pytest.raises(anclaje.CabeceraInvalida):
        anclaje.leer_cabecera(GENESIS[:72] + struct.pack("<I", bits) + GENESIS[76:])


def test_la_cabecera_de_otro_bloque_no_confirma(almacen, calendario, facil):
    llenar(almacen, "a")
    sellar(almacen)
    confirmada(almacen, calendario)
    otra = minar(bytes(32))
    revision = anclaje.revisar(almacen, [otra])
    assert revision.recibos[0].bloques[0].hora is None
    assert len(revision.ajenas) == 1


def test_rehacer_la_cadena_deja_el_recibo_sin_lote(almacen, calendario):
    llenar(almacen, "a")
    sellar(almacen)
    anclar(almacen, calendario)
    a_mano(almacen, "DELETE FROM hojas", "DELETE FROM lotes",
           "UPDATE notas SET titulo = 'x'")
    sellar(almacen)

    revision = anclaje.revisar(almacen)
    assert "ya no está" in revision.recibos[0].problema
    assert revision.sin_recibo == [1]


@pytest.mark.parametrize("cambio", ["basura", "otro"])
def test_un_recibo_cambiado_se_nota(almacen, calendario, cambio):
    for ruta in "ab":
        llenar(almacen, ruta)
        sellar(almacen)
    anclar(almacen, calendario)
    uno, dos = almacen.recibos()
    uno.recibo = b"basura" if cambio == "basura" else dos.recibo
    almacen.guardar_recibo(uno)
    revisados = anclaje.revisar(almacen).recibos
    assert revisados[0].problema and not revisados[1].problema


# --- Exportar


def test_exportar_da_archivos_que_cualquiera_comprueba(almacen, calendario, tmp_path):
    llenar(almacen, "a")
    lote = sellar(almacen).lote
    anclar(almacen, calendario)
    carpeta = tmp_path / "fuera"

    assert anclaje.exportar(almacen, carpeta) == [carpeta / "lote-1.json.ots"]

    datos = (carpeta / "lote-1.json").read_bytes()
    assert hashlib.sha256(datos).hexdigest() == lote.hash
    with (carpeta / "lote-1.json").open("rb") as abierto:
        mismo = DetachedTimestampFile.from_fd(OpSHA256(), abierto)
    recibo = (carpeta / "lote-1.json.ots").read_bytes()
    assert leer(recibo).file_digest == mismo.file_digest
    with pytest.raises(FileExistsError):
        anclaje.exportar(almacen, carpeta)


# --- Comandos


@pytest.fixture
def db(destino, monkeypatch):
    monkeypatch.delenv("COTEJO_DB", raising=False)
    almacen = abrir(destino)
    llenar(almacen, "a")
    sellar(almacen)
    almacen.cerrar()
    return destino


def falla(*argumentos):
    with pytest.raises(SystemExit) as fin:
        cli.main(list(argumentos))
    return fin.value.code


def test_cli_anclar_sin_confirmar_solo_avisa(db, calendario, capsys):
    assert falla("anclar", "--db", db, "--calendario", calendario.url) == 1
    captura = capsys.readouterr()
    for dicho in ("No se publicó nada", "público", "no se puede deshacer",
                  "--confirmo-publicar", "Lotes sin anclar: 1"):
        assert dicho in captura.out + captura.err
    assert calendario.recibidos == []


def test_cli_anclar_exige_calendario(db):
    assert falla("anclar", "--db", db, "--confirmo-publicar") == 2


def test_cli_no_admite_la_confirmacion_abreviada(db, calendario):
    assert falla("anclar", "--db", db, "--conf", "--calendario", calendario.url) == 2
    assert calendario.recibidos == []


def test_cli_de_punta_a_punta(db, calendario, capsys, facil, tmp_path):
    de = ["--db", db, "--calendario", calendario.url]
    cli.main(["anclar", *de, "--confirmo-publicar"])
    assert "Lotes anclados: 1" in capsys.readouterr().out

    cli.main(["anclajes", "--db", db])
    salida = capsys.readouterr().out
    assert "Lote 1: pendiente" in salida and "todavía no prueba nada" in salida

    calendario.confirmado = True
    cli.main(["anclajes", *de, "--completar"])
    salida = capsys.readouterr().out
    assert f"bloque {ALTURA}" in salida and "sin contrastar" in salida

    almacen = abrir(db)
    raiz = anclaje.revisar(almacen).recibos[0].bloques[0].raiz
    almacen.cerrar()
    assert raiz in salida
    cabecera = minar(bytes.fromhex(raiz)[::-1]).hex()
    cli.main(["anclajes", "--db", db, "--cabecera", cabecera,
              "--exportar", str(tmp_path / "x")])
    salida = capsys.readouterr().out
    assert "ya existía el 2027-01-15 08:00 UTC" in salida
    assert (tmp_path / "x" / "lote-1.json.ots").exists()

    assert falla("anclajes", "--db", db, "--cabecera", minar(bytes(32)).hex()) == 1
    assert falla("anclajes", "--db", db, "--cabecera", "zz") == 2
    assert falla("anclajes", "--db", db, "--exportar", str(tmp_path / "x")) == 1


def test_cli_si_nadie_acepta_falla(db, calendario, capsys):
    calendario.responder = b"\x00"
    assert falla("anclar", "--db", db, "--calendario", calendario.url,
                 "--confirmo-publicar") == 1
    assert "pudo" in capsys.readouterr().err


def test_cli_un_recibo_sin_lote_falla(db, calendario, capsys):
    cli.main(["anclar", "--db", db, "--calendario", calendario.url,
              "--confirmo-publicar"])
    almacen = abrir(db)
    a_mano(almacen, "DELETE FROM hojas", "DELETE FROM lotes")
    almacen.cerrar()
    assert falla("anclajes", "--db", db) == 1
    assert "ya no está" in capsys.readouterr().out


def test_cli_sin_anclajes_lo_dice(db, capsys):
    assert falla("anclajes", "--db", db) == 1
    assert "Nada anclado" in capsys.readouterr().out


@pytest.mark.parametrize("comando", ["anclar", "anclajes"])
def test_cli_no_crea_la_base(tmp_path, comando):
    ruta = tmp_path / "no.db"
    assert falla(comando, "--db", str(ruta)) == 1
    assert not ruta.exists()


def test_cli_sin_el_extra_lo_explica(db, monkeypatch, capsys):
    monkeypatch.delattr(sys.modules["cotejo"], "anclaje")
    monkeypatch.delitem(sys.modules, "cotejo.anclaje")
    monkeypatch.setitem(sys.modules, "opentimestamps.calendar", None)
    assert falla("anclajes", "--db", db) == 2
    assert "cotejo[anclaje]" in capsys.readouterr().err


def test_ronda_y_sellar_no_anclan():
    """Anclar solo pasa con su comando."""
    for archivo in ("ronda.py", "sello.py"):
        texto = (Path(cli.__file__).parent / archivo).read_text()
        assert "anclaje" not in texto
