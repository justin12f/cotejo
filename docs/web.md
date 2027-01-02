# La web

Páginas y una API para consultar el archivo. Solo leen: nada de lo que se pide desde la web cambia la base.

## Arrancarla

```
pip install '.[web]'             # con PostgreSQL: '.[web,postgres]'
COTEJO_DB=cotejo.db cotejo web
```

Queda en <http://127.0.0.1:8000>. Opciones:

| Opción | Por omisión | Para qué |
| --- | --- | --- |
| `--host H` | `127.0.0.1` | Dirección en la que escucha. Con el valor por omisión solo entra esta máquina |
| `--puerto P` | `8000` | Puerto |
| `--db RUTA` | `COTEJO_DB` o `cotejo.db` | El archivo SQLite o la dirección `postgresql://` |

Las historias aparecen después de `cotejo agrupar`, y las pruebas después de `cotejo sellar`.

Si la base no existe, la web responde como un archivo vacío y no la crea. Si es de una versión anterior y le faltan tablas, responde 503: cualquier orden que escriba, como `cotejo ronda`, la pone al día.

## Páginas y API

| Página | API | Qué da |
| --- | --- | --- |
| `/` | `GET /api/historias` | Historias recientes. `medios=1` incluye las de un solo medio |
| `/historia/{id}` | `GET /api/historias/{id}` | Cronología y medios independientes |
| `/buscar` | `GET /api/buscar` | Notas por texto (`q`), `medio` y `orden` (`recientes` o `antiguas`) |
| `/nota/{id}` | `GET /api/notas/{id}` | Una nota, sus versiones, qué cambió y sus copias |
| `/nota/{id}/prueba.json` | `GET /api/notas/{id}/prueba` | Su prueba de existencia |
| `/medios` | `GET /api/medios` | Los medios y cuánto hay de cada uno |
| `/comprobar` | `POST /api/comprobar` | Comprueba una prueba. No la guarda |
| `/metodo` | | Cómo funciona y qué no demuestra |

La API describe sus parámetros en `/api/openapi.json`. Sus fechas van en UTC; las páginas usan la hora del centro de México. Si hay más resultados, `siguiente` trae la dirección de la página que sigue.

```
curl 'http://127.0.0.1:8000/api/buscar?q=presupuesto'
curl --data-binary @prueba.json http://127.0.0.1:8000/api/comprobar
```

`GET /salud` responde 200 si el proceso está vivo. No consulta la base, así que no avisa si está caída.

## Qué no se enseña

El texto completo de una nota no sale nunca, tampoco por la API: es de sus autores. Solo se ve:

- el principio: 300 caracteres como mucho, y nunca más de la mitad del texto;
- de cada cambio entre versiones, fragmentos cortos: 600 caracteres en total y nunca más de la quinta parte del texto.

Una búsqueda enseña siempre el principio de la nota, no lo que rodea a lo buscado. Si no, con muchas búsquedas se podría reconstruir el texto.

Todo esto se decide en `cotejo/web/vista.py`, por donde pasan las páginas y la API.

## Seguridad

- Lo que viene de los medios se escapa siempre, y solo se enlaza a direcciones `http` y `https`.
- No hay JavaScript ni nada de otros sitios, y las cabeceras (CSP) lo impiden.
- Un envío de más de 64 kB recibe un 413. Cada consulta a la base tiene 10 segundos, y hay 8 a la vez como mucho.
- Un error de la base se anota en el servidor. Quien visita la página solo ve un aviso.
- Para no guardar qué busca cada reportero, la web no lleva registro de visitas.

## Publicarla

Ponla detrás de un proxy con HTTPS. El proxy tiene que poner lo que la web no trae:

- **Límite de peticiones por visitante.** Sin él, una sola persona puede ocupar todas las consultas.
- **Registro de visitas apagado**, o sin los parámetros de la dirección. Si no, guardará las búsquedas.

Con PostgreSQL, conecta la web con un usuario que solo pueda leer. La web ya abre la base en modo de solo lectura; el usuario lo garantiza aunque la web tenga un fallo.
