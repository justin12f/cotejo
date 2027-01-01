# Cotejo, capa 1: plan de implementación

> Para quien ejecute: usar superpowers:executing-plans (o subagent-driven-development), tarea por tarea.

**Meta:** descubrir, descargar, limpiar, deduplicar y guardar notas de 15 medios mexicanos.
**Diseño:** `docs/superpowers/specs/2027-01-01-capa1-captura-design.md` (aprobado).
**Con qué:** Python 3.14, feedparser, trafilatura, Obscura, Ollama (`bge-m3`, descarga de ~1.2 GB), SQLite, Postgres + pgvector, pytest.

## Reglas para todas las tareas
- Sin servicios de pago; DeepSeek apagado (solo el punto de conexión).
- Obscura siempre con `--obey-robots`; un 403 se respeta.
- Repo público: nada de datos privados; no se hace push.
- Cada tarea: prueba que falla, código, `pytest` en verde, commit local (el correo de git queda en el historial).
- Pruebas sin internet, con HTML y RSS de ejemplo en `tests/datos/`.

## Riesgos que las pruebas deben cubrir
1. Un RSS roto o vacío: se registra y la ronda sigue (tarea 3).
2. Una página de bloqueo o un muro de pago que parece nota: texto de menos de 200 caracteres no se guarda (tarea 5).
3. La misma URL con parámetros de rastreo (`utm_*`): cuenta como una sola (tarea 3).
4. Fechas ausentes o en el futuro: manda la fecha en que la vimos (tarea 2).
5. Ollama apagado: se guarda la nota y el parecido queda pendiente (tarea 6).

## Tareas

### Task 1: Esqueleto y tipos
Archivos: `pyproject.toml`, `.gitignore` (excluye la base y `.venv`), `fuentes.toml`, `cotejo/modelos.py`, `cotejo/fuentes.py`.
Produce: `Fuente(nombre, rss, descargador="obscura")`, `Nota(url, fuente, titulo, texto, autor, fecha_declarada, visto_en, hash)`, `leer_fuentes(ruta) -> list[Fuente]`.
Prueba: `fuentes.toml` da 15 fuentes con URL `https`.
Primer commit: incluye `IDEA.md`, `LICENSE`, el diseño y este plan (en `docs/superpowers/plans/`).

### Task 2: Almacén SQLite
Archivo: `cotejo/almacen/sqlite.py`; interfaz en `cotejo/almacen/base.py`.
Produce: `guardar(nota) -> int`, `versiones(url)`, `por_hash(h)`, `enlazar(id, original_id, tipo, puntaje)`, `vectores_recientes(dias)`, `buscar(texto)`, `por_revisar(ahora)`, `registrar_error(fuente, mensaje)`.
Pruebas: guardar dos veces no duplica; texto cambiado crea versión 2 y conserva la 1; `buscar` ordena por `visto_en` aunque la fecha declarada falte o sea futura.

### Task 3: Descubrir
Archivo: `cotejo/descubrir.py`. Produce: `normalizar(url) -> str`, `descubrir(fuente) -> list[str]`, `ErrorFuente`.
Pruebas: quita `utm_*` y fragmentos; RSS roto lanza `ErrorFuente`.

### Task 4: Descargar
Archivo: `cotejo/descargar.py`. Produce: `Descargador = Callable[[str], str]`, `obscura(url) -> str`, `ErrorDescarga`.
Primero comprobar qué devuelve `obscura fetch` ante robots.txt y ante un 403, y fijarlo en la prueba.
Pruebas: el comando lleva `--obey-robots --dump html`; fallo o tiempo agotado (60 s) lanza `ErrorDescarga`.

### Task 5: Limpiar
Archivo: `cotejo/limpiar.py`. Produce: `limpiar(html, url, fuente, visto_en) -> Nota | None`.
Pruebas: el menú y la publicidad no salen en el texto; menos de 200 caracteres da `None`; espacios distintos dan el mismo hash.

### Task 6: Deduplicar
Archivos: `cotejo/embeddings.py`, `cotejo/deduplicar.py`.
Produce: `embeber(texto) -> list[float] | None`, `clasificar(nota, almacen, embeber) -> tuple[str, int | None, float]` con `nueva`, `version`, `copia` o `parecida`.
Umbral inicial de coseno 0.92, contra notas de los últimos 7 días.
Pruebas (con vectores falsos): un caso por cada clase; sin Ollama da `nueva` y queda pendiente.

### Task 7: Ronda y CLI
Archivos: `cotejo/ronda.py`, `cotejo/cli.py`.
Produce: `ronda(fuentes, almacen, descargadores, embeber) -> Resumen`; comandos `cotejo ronda`, `cotejo buscar`, `cotejo historia`.
Secuencial, 2 s de pausa por sitio; revisita notas de menos de 48 h si pasaron 6 h.
Pruebas: una fuente rota no detiene las demás; segunda ronda no duplica; `historia huachicol` sale en orden de `visto_en`.

### Task 8: Almacén Postgres
Archivo: `cotejo/almacen/postgres.py`; se elige con `COTEJO_DB`.
Las pruebas de la tarea 2 corren contra las dos bases; las de Postgres se saltan sin `COTEJO_TEST_PG`, y hay que correrlas al menos una vez con un Postgres local antes de dar la tarea por hecha.

### Task 9: Prueba real y README
Correr dos rondas con los 15 medios; ajustar el umbral con 20 pares revisados a mano.
Meta: 12 medios o más sin intervención, sin duplicados, huachicol en dos o más medios.
README con instalación y tiempo y memoria medidos por nota. Marcar los medios cuyo texto salió vacío.

### Task 10: Puppeteer (solo si la tarea 9 marca algún medio)
Archivos: `node/descargar.js`, `cotejo/descargar.py` (`puppeteer(url) -> str`), contra `obscura serve` solo en local.
Prueba: una página local que solo muestra el texto tras un clic o desplazamiento se extrae completa; respeta robots.txt.
