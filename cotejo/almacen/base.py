"""Interfaz común de los almacenes."""

from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from cotejo.modelos import Nota
from cotejo.analisis.tipos import Ausencia, Comparacion, Edicion, Extraccion


class SinVectores(Exception):
    """No se rehace la agrupación: ninguna nota tiene vector del modelo actual."""


class SinBase(Exception):
    """Todavía no hay base: nadie ha guardado nada."""


class BaseAntigua(Exception):
    """A la base le falta algo; cualquier comando de `cotejo` que la abra lo crea."""


class Excluida(Exception):
    """No se guarda: su dirección está en la lista de exclusión."""


# Las que usa la web.
TABLAS = ("notas", "enlaces", "temas", "lotes", "hojas")
# Una consulta de la web no puede durar más.
SEGUNDOS_LECTURA = 10
# Con texto, Postgres deja de contar aquí: las páginas que se pueden abrir y una más.
TOPE_CONTADAS = 20_001


def revisar_tablas(hay: set[str]) -> None:
    """Lanza `SinBase` o `BaseAntigua` si no se puede leer con lo que hay."""
    if "notas" not in hay:
        raise SinBase
    faltan = set(TABLAS) - hay
    if faltan:
        raise BaseAntigua(", ".join(sorted(faltan)))


@dataclass
class Fila:
    """Resultado de una búsqueda."""

    id: int
    url: str
    fuente: str
    titulo: str
    visto_en: datetime
    original_id: int | None  # None si no está enlazada a otra nota
    tipo: str | None  # "copia" o "parecida"; None sin enlace
    version: int  # 1 es la primera que se guardó de esa URL
    versiones: int  # cuántas hay de esa URL
    primera_id: int  # id de la versión 1


@dataclass
class Resultado(Fila):
    """Nota de un tramo de la búsqueda."""

    texto: str
    en_titulo: bool  # lo buscado está en el título; si no, en el extracto


@dataclass
class Medio:
    """Lo que hay guardado de un medio."""

    nombre: str
    notas: int  # direcciones distintas
    versiones: int
    primera: datetime | None  # cuándo se vio la primera; None si no se puede leer
    ultima: datetime | None


@dataclass
class Miembro(Fila):
    """Nota de una historia."""

    historia: int
    puntaje: float | None  # None si la abrió o si siguió a su original
    asignada_en: datetime


@dataclass
class NotaTema:
    """Lo que se necesita de una nota para agruparla."""

    id: int
    primera_id: int  # id de la versión 1 de su URL
    original_id: int | None
    visto_en: datetime
    tiene_vector: bool  # del modelo actual
    historia: int | None
    vector: list[float] | None = None  # se lee aparte, con `vectores_de`


@dataclass
class Lote:
    """Notas selladas juntas. Los hashes van en hexadecimal."""

    lote: int  # 1, 2, 3...
    anterior: str | None  # hash del lote anterior; None en el primero
    raiz: str  # del árbol de Merkle de sus hojas
    hojas: int  # cuántas
    sellado_en: str  # texto: entra tal cual en el hash
    hash: str  # de todo lo anterior


@dataclass
class Hoja:
    """Una nota dentro de su lote."""

    id: int  # de la nota
    lote: int
    posicion: int  # desde 0
    hoja: str  # hash de la nota al sellarla


def guardable(texto: str) -> str:
    """Sin lo que una base no admite: NUL (Postgres) y sustitutos sueltos."""
    return texto.replace("\0", "").encode("utf-8", "replace").decode("utf-8")


@dataclass
class Recibo:
    """Prueba de que el hash de un lote se publicó fuera (ver `cotejo.anclaje`)."""

    hash: str  # del lote, en hexadecimal
    lote: int  # qué número tenía al anclarlo
    recibo: bytes  # archivo .ots
    enviado_en: str  # según esta máquina: no prueba nada


class Almacen(Protocol):
    def guardar(self, nota: Nota, del_archivo: bool = False) -> int:
        """Guarda la nota; si su hash es el de la última versión, devuelve ese id.

        Lanza `Excluida` si su dirección está excluida. Con `del_archivo` queda
        marcada como capturada del archivo del medio: no se revisita, no entra
        en parecidos ni historias y en `pagina` va detrás de las demás.
        """

    def del_archivo(self, ids: list[int]) -> set[int]:
        """Cuáles de esas notas se capturaron del archivo del medio."""

    def excluir(self, url: str, cuando: datetime) -> list[int]:
        """Impide volver a guardar una dirección; no borra lo que ya haya.

        Devuelve los ids de las notas que siguen archivadas con ella.
        """

    def readmitir(self, url: str) -> bool:
        """Quita una exclusión; False si no la había."""

    def excluida(self, url: str) -> bool:
        """Si la dirección está excluida, escrita de cualquier forma."""

    def exclusiones(self) -> list[tuple[str, datetime]]:
        """Hash de cada dirección excluida y desde cuándo, por antigüedad."""

    def versiones(self, url: str) -> list[Nota]:
        """Versiones de una URL, de la más antigua a la más nueva."""

    def id_ultima(self, url: str) -> int | None:
        """Id de la versión más nueva de una URL."""

    def por_hash(self, h: str) -> int | None:
        """Id de la primera nota vista con ese hash."""

    def enlazar(self, id: int, original_id: int, tipo: str, puntaje: float) -> None:
        """Registra que una nota es copia o parecida a otra."""

    def guardar_vector(self, id: int, vector: list[float]) -> None:
        """Guarda el vector y su modelo; sin vector queda pendiente."""

    def vectores_recientes(self, dias: int) -> list[tuple[int, list[float]]]:
        """Vectores del modelo actual de las notas vistas en los últimos `dias` días."""

    def sin_vector(self) -> list[int]:
        """Notas sin vector del modelo actual, de la más nueva a la más vieja."""

    def texto_de(self, id: int) -> str:
        """El texto de una nota."""

    def marcar_visto(self, id: int, cuando: datetime) -> None:
        """Anota la última visita a la URL de la nota."""

    def por_revisar(self, ahora: datetime) -> list[str]:
        """URLs vistas hace menos de 48 h y sin visita desde hace 6 h o más."""

    def buscar(self, texto: str) -> list[Fila]:
        """Busca en título y texto; ordena por `visto_en` ascendente."""

    def historia(self, texto: str) -> list[Fila]:
        """Como `buscar`, más las otras versiones de cada URL que coincide."""

    def agrupando(self, rehacer: bool) -> AbstractContextManager[list[NotaTema]]:
        """Todas las notas, sin vectores, en orden de captura y en una transacción.

        Nadie más agrupa hasta salir; si sale con un error no queda nada. Con
        `rehacer` primero borra lo asignado; si ninguna nota tiene vector del
        modelo actual lanza `SinVectores` y no borra nada.
        """

    def vectores_de(self, ids: list[int]) -> dict[int, list[float]]:
        """Vectores del modelo actual de esas notas."""

    def asignar_tema(
        self, id: int, historia: int, puntaje: float | None, cuando: datetime
    ) -> None:
        """Pone una nota en una historia. Solo dentro de `agrupando`."""

    def miembros(self, historia: int | None = None) -> list[Miembro]:
        """Notas agrupadas (de una historia o de todas), por `visto_en`."""

    def sellando(self) -> AbstractContextManager[None]:
        """Transacción para sellar: nadie más sella hasta salir.

        Si sale con un error no queda nada.
        """

    def leyendo(self) -> AbstractContextManager[None]:
        """Transacción en la que todas las lecturas ven el mismo momento."""

    def nota(self, id: int) -> Nota | None:
        """Una nota; ValueError si alguna de sus fechas no se puede leer."""

    def notas(self, selladas: bool) -> Iterator[tuple[int, Nota | None]]:
        """Notas ya selladas, o por sellar, por id; None si no se puede leer.

        Las va leyendo: consumir entero, dentro de `sellando` o `leyendo`.
        """

    def cuantas_sin_sellar(self) -> int:
        """Notas que no están en ningún lote."""

    def agregar_lote(self, lote: Lote, hojas: list[tuple[int, str]]) -> None:
        """Guarda un lote y sus (id de nota, hoja). Solo dentro de `sellando`."""

    def lotes(self) -> list[Lote]:
        """Todos los lotes, del primero al último."""

    def hojas(self, lote: int | None = None) -> Iterator[Hoja]:
        """Hojas de un lote o de todos, por lote y posición."""

    def hoja_de(self, id: int) -> Hoja | None:
        """La hoja de una nota, aunque la nota ya no esté."""

    def guardar_recibo(self, recibo: Recibo) -> None:
        """Guarda un recibo; si ya había uno de ese hash, cambia solo su contenido."""

    def recibos(self) -> list[Recibo]:
        """Todos los recibos, por lote."""

    # --- Para la web
    #
    # Una fecha que no se puede leer llega como None y se ordena al final.

    def pagina(
        self, texto: str = "", *, fuente: str | None = None, antiguas: bool = False,
        limite: int = 20, desde: int = 0,
    ) -> tuple[list[Resultado], int]:
        """Un tramo de las notas que contienen el texto, y cuántas son en total.

        Busca solo en lo que la web enseña, el título y el extracto: si no, a
        base de búsquedas se podría ir adivinando el texto completo. Van primero las más nuevas, salvo con `antiguas`. Sin texto las da todas.
        Si el tramo está vacío, el total es 0.
        """

    def fila(self, id: int) -> Fila | None:
        """Una nota como sale en las búsquedas."""

    def derivadas(self, id: int, limite: int) -> list[Fila]:
        """Copias y parecidas enlazadas a una nota, por `visto_en`."""

    def versiones_de(self, id: int) -> list[tuple[int, Nota | None]]:
        """Versiones de la URL de una nota, por id; None si no se puede leer."""

    def medios(self) -> list[Medio]:
        """Resumen de cada medio, sin orden."""

    def historias_recientes(
        self, min_fuentes: int, antes: tuple[int, datetime] | None, limite: int
    ) -> list[tuple[int, datetime]]:
        """Historias y cuándo se vio su última nota, de la más reciente atrás.

        Con `antes` sigue después de esa. Cuenta medios, no si son independientes.
        Omite las que no tienen ninguna fecha legible.
        """

    def miembros_de(self, historias: list[int]) -> list[Miembro]:
        """Notas de esas historias, por `visto_en`."""

    def historia_de(self, id: int) -> int | None:
        """La historia de una nota; None si no tiene."""

    def registrar_error(self, fuente: str, mensaje: str) -> None:
        """Guarda un error de captura."""

    # --- Para el análisis

    def registrar_ausencia(self, url: str, estado: int, cuando: datetime) -> None:
        """Anota que la dirección respondió 404 o 410; sigue la ausencia abierta."""

    def registrar_vuelta(self, url: str, cuando: datetime) -> None:
        """Cierra la ausencia abierta de la dirección, si la hay."""

    def ausencias(self, fuente: str | None = None) -> list[Ausencia]:
        """Ausencias de un medio o de todos, por la primera visita fallida."""

    def ediciones(self, fuente: str | None = None) -> list[Edicion]:
        """Versiones posteriores a la primera, por `visto_en`."""

    def notas_por_medio(self) -> dict[str, int]:
        """Direcciones distintas de cada medio."""

    def extracciones(self, notas: list[int]) -> dict[int, Extraccion]:
        """Las extracciones que haya de esas notas, también las fallidas."""

    def guardar_extraccion(self, extraccion: Extraccion) -> None:
        """La guarda, salvo que ya haya una sin fallos: esa no se sustituye."""

    def comparacion(self, historia: int) -> Comparacion | None:
        """La última comparación de una historia."""

    def guardar_comparacion(self, comparacion: Comparacion) -> None:
        """Sustituye la comparación de esa historia."""

    def cerrar(self) -> None:
        """Libera la conexión."""
