"""La aplicación: rutas de la web y de la API.

Todo es de solo lectura. El comprobador recibe una prueba, pero no guarda nada.
"""

import json
import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timezone
from pathlib import Path as Ruta
from typing import Annotated, Literal
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

import uvicorn
from fastapi import FastAPI, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp

from cotejo import sello
from cotejo.almacen import abrir_lectura, es_postgres
from cotejo.almacen.base import Almacen, BaseAntigua, SinBase
from cotejo.web import vista
from cotejo.web.ajustes import Ajustes
from cotejo.web.limite import Limitar
from cotejo.web.proteger import Proteger
from cotejo.web.textos import legible

registro = logging.getLogger("uvicorn.error")
AQUI = Ruta(__file__).parent
ZONA = ZoneInfo("America/Mexico_City")
MESES = "ene feb mar abr may jun jul ago sep oct nov dic".split()
MAX_ID = 2**63 - 1
# Consultas a la base a la vez, y segundos que una espera su turno.
CONSULTAS = 8
ESPERA = 5

ERRORES = {
    400: "La dirección o el envío tienen un dato que no vale.",
    404: "Aquí no hay nada con esa dirección.",
    405: "Este archivo es de solo lectura.",
    408: "El envío tardó demasiado en llegar. Inténtalo otra vez.",
    413: "El envío es demasiado grande: una prueba ocupa unos 3 kB.",
    429: "Hiciste demasiadas peticiones seguidas. Espera un poco y sigue.",
    500: "Algo falló al preparar esta página. Queda anotado en el servidor.",
    503: "El archivo no responde en este momento. Inténtalo en unos minutos.",
}

Id = Annotated[int, Path(ge=1, le=MAX_ID)]
Pagina = Annotated[int, Query(ge=1, le=vista.MAX_PAGINA)]
Busqueda = Annotated[str, Query(max_length=200)]
Orden = Literal["recientes", "antiguas"]
MinMedios = Annotated[int, Query(ge=1, le=100)]


class Aviso(HTTPException):
    """Error con un mensaje escrito para quien lo lee."""


# --- Formatos


def _utc(fecha: datetime) -> str:
    return fecha.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _iso(valor: object) -> str:
    if isinstance(valor, datetime):
        # Una hora sin zona no se convierte: no se sabe de dónde es.
        return _utc(valor) if valor.tzinfo else valor.isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    raise TypeError(type(valor))


def _dia(fecha: date) -> str:
    return f"{fecha.day} {MESES[fecha.month - 1]} {fecha.year}"


def _fecha(valor: date | datetime) -> str:
    """Para leer: en hora del centro de México, o solo el día si no hay hora."""
    if not isinstance(valor, datetime):
        return _dia(valor)
    if valor.tzinfo:
        valor = valor.astimezone(ZONA)
    return f"{_dia(valor)}, {valor:%H:%M}"


def _enlace(url: str) -> str | None:
    """La dirección, si se puede enlazar sin riesgo: solo http y https."""
    try:
        partes = urlsplit(url)
    except ValueError:
        return None
    return url if partes.scheme in ("http", "https") and partes.netloc else None


def _es_correo(contacto: str) -> bool:
    return not contacto.startswith(("http://", "https://"))


def _con(ruta: str, **parametros: object) -> str:
    """Una dirección con los parámetros que tengan valor."""
    consulta = urlencode({c: v for c, v in parametros.items() if v not in (None, "")})
    return f"{ruta}?{consulta}" if consulta else ruta


def _numero(n: int) -> str:
    return f"{n:,}".replace(",", "\u202f")


plantillas = Environment(
    loader=FileSystemLoader(AQUI / "plantillas"),
    autoescape=True,  # todo, sea cual sea el nombre de la plantilla
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)
plantillas.filters.update(fecha=_fecha, iso=_iso, enlace=_enlace, numero=_numero)
plantillas.globals["con"] = _con
plantillas.tests["correo"] = _es_correo


def _pagina(plantilla: str, estado: int = 200, **datos: object) -> HTMLResponse:
    return HTMLResponse(
        plantillas.get_template(plantilla).render(datos, estado=estado), estado
    )


def _json(datos: object, estado: int = 200, **cabeceras: str) -> Response:
    return Response(
        json.dumps(datos, ensure_ascii=False, default=_iso),
        estado, cabeceras, "application/json",
    )


def _corte(texto: str | None) -> vista.Corte | None:
    """Inversa de `_marca`."""
    if not texto:
        return None
    try:
        fecha, _, id = texto.rpartition("_")
        cuando, numero = datetime.fromisoformat(fecha), int(id)
        if cuando.tzinfo is None or not 1 <= numero <= MAX_ID:
            raise ValueError
        return numero, cuando.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise HTTPException(400) from None


def _marca(corte: vista.Corte | None) -> str | None:
    return corte and f"{_utc(corte[1])}_{corte[0]}"


# --- La base


class Lector:
    """Abre la base para una petición, sin crearla ni poder cambiarla."""

    def __init__(self, destino: str):
        self.destino = destino
        self.turnos = threading.BoundedSemaphore(CONSULTAS)
        self.errores: tuple[type[Exception], ...] = (sqlite3.Error,)
        if es_postgres(destino):
            import psycopg

            self.errores += (psycopg.Error,)

    @contextmanager
    def __call__(self, instantanea: bool = True) -> Iterator[Almacen]:
        """Con `instantanea`, todo lo que se lea es del mismo momento."""
        if not self.turnos.acquire(timeout=ESPERA):
            raise Aviso(503, "Hay demasiadas consultas a la vez. Inténtalo en unos segundos.")
        try:
            almacen = abrir_lectura(self.destino)
            try:
                with almacen.leyendo() if instantanea else nullcontext():
                    yield almacen
            finally:
                almacen.cerrar()
        except SinBase:
            # No vale enseñar un archivo vacío: puede ser una ruta mal puesta.
            registro.error("No hay una base de Cotejo en %s", "esa base de Postgres"
                           if es_postgres(self.destino) else self.destino)
            raise Aviso(
                503, "No hay ningún archivo donde se buscó. Quien lo administra debe"
                " revisar COTEJO_DB o --db; si es nuevo, lo crea `cotejo ronda`.",
            ) from None
        except BaseAntigua as error:
            registro.error("A la base le falta: %s", error)
            raise Aviso(
                503, "La base es de una versión anterior de Cotejo. Quien la administra"
                " la actualiza con cualquier comando, por ejemplo `cotejo temas`.",
            ) from None
        except self.errores as error:
            registro.error("No se pudo leer la base: %s: %s", type(error).__name__, error)
            raise HTTPException(503) from None
        finally:
            self.turnos.release()


# --- Rutas


def crear(destino: str, ajustes: Ajustes = Ajustes()) -> ASGIApp:
    """La aplicación sobre una base: un archivo SQLite o un DSN de Postgres."""
    contacto = ajustes.contacto
    leer = Lector(destino)
    app = FastAPI(
        title="API de Cotejo",
        description="Solo lectura. Dice lo que el archivo vio, no qué es verdad. Las"
        " fechas van en UTC. `siguiente` es la dirección de la página que sigue.",
        version="1",
        contact=contacto and {
            "name": "Correcciones y datos personales",
            "email" if _es_correo(contacto) else "url": contacto,
        },
        openapi_url="/api/openapi.json",
        docs_url=None,  # cargan guiones de otros sitios
        redoc_url=None,
        redirect_slashes=False,
    )
    app.mount("/estatico", StaticFiles(directory=AQUI / "estatico"))

    def _html(plantilla: str, estado: int = 200, **datos: object) -> HTMLResponse:
        return _pagina(plantilla, estado, contacto=contacto, **datos)

    def html(ruta: str):
        return app.get(ruta, include_in_schema=False)

    def _error(request: Request, estado: int, mensaje: str) -> Response:
        if request.url.path.startswith("/api/"):
            return _json({"error": mensaje}, estado)
        return _html("error.html", estado, mensaje=mensaje)

    @app.exception_handler(HTTPException)
    def error_http(request: Request, error: HTTPException) -> Response:
        estado = error.status_code
        mensaje = error.detail if isinstance(error, Aviso) else ERRORES.get(
            estado, f"Error {estado}.")
        respuesta = _error(request, estado, mensaje)
        respuesta.headers.update(error.headers or {})
        return respuesta

    @app.exception_handler(RequestValidationError)
    def error_de_datos(request: Request, error: RequestValidationError) -> Response:
        de_la_ruta = any(e["loc"][0] == "path" for e in error.errors())
        estado = 404 if de_la_ruta else 400
        return _error(request, estado, ERRORES[estado])

    @app.exception_handler(vista.Ilegible)
    def error_ilegible(request: Request, _: vista.Ilegible) -> Response:
        return _error(
            request, 500, "Un dato guardado de esta nota no se puede leer: la base se"
            " cambió por fuera. `cotejo verificar` dice qué notas están alteradas.")

    @app.exception_handler(Exception)
    def error_inesperado(request: Request, _: Exception) -> Response:
        return _error(request, 500, ERRORES[500])

    @app.get("/salud", include_in_schema=False)
    async def salud() -> Response:
        """El proceso responde. No mira la base."""
        return _json({"estado": "ok"})

    @app.get("/api/contacto")
    async def api_contacto() -> Response:
        """Dónde pedir correcciones o la retirada de datos personales."""
        return _json({"contacto": contacto})

    # --- Inicio e historias

    def _historias(ruta: str, medios: int, antes: str | None) -> dict:
        corte = _corte(antes)
        with leer() as almacen:
            lista, siguiente = vista.historias(almacen, medios, corte)
        return {
            "historias": lista,
            "siguiente": siguiente
            and _con(ruta, medios=medios, antes=_marca(siguiente)),
        }

    @html("/")
    def inicio(medios: MinMedios = 2, antes: str | None = None) -> Response:
        datos = _historias("/", medios, antes)
        with leer() as almacen:
            archivo = vista.medios(almacen)
        return _html(
            "inicio.html", **datos, min_medios=medios, seguido=bool(antes),
            total=sum(m["notas"] for m in archivo), cuantos_medios=len(archivo),
            ultima=max((m["ultima_vez"] for m in archivo if m["ultima_vez"]), default=None),
        )

    @app.get("/api/historias")
    def api_historias(medios: MinMedios = 2, antes: str | None = None) -> Response:
        """Historias de `medios` medios independientes o más, la última en moverse
        primero."""
        return _json(_historias("/api/historias", medios, antes))

    def _historia(ruta: str, id: int, numero: int) -> dict:
        with leer() as almacen:
            datos = vista.historia(almacen, id, numero)
        if datos is None:
            raise Aviso(404, f"No hay ninguna historia #{id}. Si se volvió a agrupar"
                        " el archivo, pudo cambiar de número.")
        if not datos["notas"]:
            raise HTTPException(404)
        hay_mas = datos.pop("hay_mas") and numero < vista.MAX_PAGINA
        return {**datos, "siguiente": _con(ruta, pagina=numero + 1) if hay_mas else None}

    @html("/historia/{id}")
    def historia(id: Id, pagina: Pagina = 1) -> Response:
        return _html("historia.html", **_historia(f"/historia/{id}", id, pagina),
                     pagina=pagina)

    @app.get("/api/historias/{id}")
    def api_historia(id: Id, pagina: Pagina = 1) -> Response:
        """Una historia y sus notas, en el orden en que se vieron."""
        return _json(_historia(f"/api/historias/{id}", id, pagina))

    # --- Notas

    def _buscar(ruta: str, q: str, medio: str, orden: str, numero: int) -> dict:
        q, medio = legible(q), medio.replace("\0", "")
        with leer() as almacen:
            datos = vista.buscar(almacen, q, medio or None, orden == "antiguas", numero)
        hay_mas = datos.pop("hay_mas") and numero < vista.MAX_PAGINA
        return {
            **datos,
            "siguiente": _con(
                ruta, q=q, medio=medio, orden=orden if orden == "antiguas" else None,
                pagina=numero + 1,
            ) if hay_mas else None,
        }

    @html("/buscar")
    def buscar(
        q: Busqueda = "", medio: Busqueda = "", orden: Orden = "recientes",
        pagina: Pagina = 1,
    ) -> Response:
        datos = _buscar("/buscar", q, medio, orden, pagina)
        with leer() as almacen:
            nombres = [m["nombre"] for m in vista.medios(almacen)]
        return _html("buscar.html", **datos, q=legible(q), medio=legible(medio),
                     orden=orden, pagina=pagina, nombres=nombres)

    @app.get("/api/buscar")
    def api_buscar(
        q: Busqueda = "", medio: Busqueda = "", orden: Orden = "recientes",
        pagina: Pagina = 1,
    ) -> Response:
        """Notas que contienen `q` en el título o en el extracto; sin `q`, todas.

        No busca en el resto del texto, que no se sirve."""
        return _json(_buscar("/api/buscar", q, medio, orden, pagina))

    def _nota(id: int) -> dict:
        with leer() as almacen:
            datos = vista.nota(almacen, id)
        if datos is None:
            raise Aviso(404, f"No hay ninguna nota #{id}.")
        return datos

    @html("/nota/{id}")
    def nota(id: Id) -> Response:
        return _html("nota.html", nota=_nota(id))

    @app.get("/api/notas/{id}")
    def api_nota(id: Id) -> Response:
        """Una nota, sus versiones y qué cambió. El texto completo no se sirve."""
        return _json(_nota(id))

    def _prueba(id: int) -> Response:
        with leer(instantanea=False) as almacen:  # `prueba` ya abre la suya
            try:
                datos = sello.prueba(almacen, id)
            except sello.SinPrueba as error:
                with almacen.leyendo():
                    existe = almacen.hoja_de(id) or almacen.versiones_de(id)
                raise Aviso(409 if existe else 404, f"Sin prueba: {error}.") from None
        return _json(datos, **{
            "Content-Disposition": f'attachment; filename="cotejo-nota-{id}.json"'})

    @html("/nota/{id}/prueba.json")
    def prueba(id: Id) -> Response:
        return _prueba(id)

    @app.get("/api/notas/{id}/prueba")
    def api_prueba(id: Id) -> Response:
        """La prueba de existencia de una nota sellada, para guardarla."""
        return _prueba(id)

    # --- Medios

    def _medios() -> list[dict]:
        with leer() as almacen:
            return vista.medios(almacen)

    @html("/medios")
    def medios() -> Response:
        return _html("medios.html", medios=_medios())

    @app.get("/api/medios")
    def api_medios() -> Response:
        """Los medios del archivo y cuántas notas hay de cada uno."""
        return _json({"medios": _medios()})

    # --- Comprobador

    def _comprobar(cuerpo: bytes) -> dict:
        try:
            resultado = vista.comprobacion(cuerpo.decode("utf-8"))
        except UnicodeDecodeError:
            resultado = vista.comprobacion("")
        if resultado["coherente"]:
            try:
                with leer() as almacen:
                    esta = vista.tiene_lote(almacen, resultado["lote"]["hash"])
            except HTTPException:
                esta = None  # no se pudo mirar; lo demás no depende de la base
            resultado["lote_en_este_archivo"] = esta
        return resultado

    @html("/comprobar")
    def comprobador() -> Response:
        return _html("comprobar.html", resultado=None)

    @app.post("/comprobar", include_in_schema=False)
    async def comprobar(request: Request) -> Response:
        async with request.form(max_files=1, max_fields=2) as formulario:
            archivo, texto = formulario.get("archivo"), formulario.get("texto")
            cuerpo = await archivo.read() if isinstance(archivo, UploadFile) else b""
            if not cuerpo and isinstance(texto, str):
                cuerpo = texto.encode("utf-8", "replace")
        if cuerpo.strip():
            resultado = await run_in_threadpool(_comprobar, cuerpo)
        else:
            resultado = {"coherente": False, "motivo": "No llegó ninguna prueba."}
        return _html("comprobar.html", resultado=resultado)

    @app.post("/api/comprobar", openapi_extra={"requestBody": {
        "required": True,
        "content": {"application/json": {"schema": {"type": "object"}}},
    }})
    async def api_comprobar(request: Request) -> Response:
        """Comprueba la prueba que va en el cuerpo. No guarda nada."""
        return _json(await run_in_threadpool(_comprobar, await request.body()))

    @html("/metodo")
    def metodo() -> Response:
        return _html("metodo.html")

    def frenada(request: Request) -> Response:
        return _error(request, 429, ERRORES[429])

    return Proteger(Limitar(app, ajustes, frenada))


def servir(destino: str, host: str, puerto: int, ajustes: Ajustes) -> None:
    """Atiende hasta que la interrumpan. No anota quién pide ni qué busca."""
    # proxy_headers: la IP de quien pide la decide `limite.py`.
    uvicorn.run(crear(destino, ajustes), host=host, port=puerto, access_log=False,
                server_header=False, proxy_headers=False)
