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

Si la base no existe, la web responde 503 y no la crea: así una ruta mal puesta no parece un archivo vacío. El registro del servidor dice qué ruta buscó. Si es de una versión anterior, también responde 503: cualquier orden que abra la base, como `cotejo temas`, la pone al día.

Lo demás se ajusta con variables de entorno, que `compose.yaml` toma de `.env`. Si una no vale, la web no arranca y dice cuál.

| Variable | Por omisión | Para qué |
| --- | --- | --- |
| `COTEJO_CONTACTO` | ninguno | Correo o dirección `http(s)` para pedir correcciones. Es público: sale en todas las páginas y en la API |
| `COTEJO_WEB_LIMITE` | `120` | Peticiones por minuto de cada visitante. `0` quita el límite |
| `COTEJO_PROXY` | ninguno | IP o red del proxy que haya delante, o varias separadas por comas. Ver [Publicarla](#publicarla) |

## Páginas y API

| Página | API | Qué da |
| --- | --- | --- |
| `/` | `GET /api/historias` | Historias recientes. `medios=1` incluye las de un solo medio |
| `/historia/{id}` | `GET /api/historias/{id}` | Cronología y medios independientes |
| `/buscar` | `GET /api/buscar` | Notas por título o extracto (`q`), `medio` y `orden` (`recientes` o `antiguas`) |
| `/nota/{id}` | `GET /api/notas/{id}` | Una nota, sus versiones, qué cambió y sus copias |
| `/nota/{id}/prueba.json` | `GET /api/notas/{id}/prueba` | Su prueba de existencia |
| `/medios` | `GET /api/medios` | Los medios y cuánto hay de cada uno |
| `/comprobar` | `POST /api/comprobar` | Comprueba una prueba. No la guarda |
| `/metodo` | | Cómo funciona y qué no demuestra |
| al pie de todas | `GET /api/contacto` | `COTEJO_CONTACTO`, o `null` |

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

La búsqueda solo mira lo que se enseña de cada nota: el título y ese principio. Si mirara el resto, aunque no lo enseñara, con muchas búsquedas se podría ir adivinando el texto. Tampoco encuentra lo que solo sale en un cambio. Para buscar en los textos completos está `cotejo buscar`, en la terminal.

De cada texto sale también su SHA-256 (`texto_sha256`). Sirve para comprobar que una copia que ya tengas es la misma.

Todo esto se decide en `cotejo/web/vista.py`, por donde pasan las páginas y la API.

## Seguridad

- Lo que viene de los medios se escapa siempre, y solo se enlaza a direcciones `http` y `https`.
- No hay JavaScript ni nada de otros sitios, y las cabeceras (CSP) lo impiden.
- Un envío de más de 64 kB recibe un 413, y uno que tarda más de 10 segundos en llegar, un 408. Cada consulta a la base tiene 10 segundos, y hay 8 a la vez como mucho.
- Cada visitante tiene un límite de peticiones por minuto, y puede hacer de golpe un cuarto de ellas. Al pasarse recibe un 429 con `Retry-After`. No cuentan `/salud` ni los archivos de `/estatico`. Un visitante es una IP o, en IPv6, una red /64: quienes salen por la misma IP comparten límite. La cuenta está en memoria, con un tope de 10 000 visitantes, y se pierde al reiniciar.
- Un error de la base se anota en el servidor. Quien visita la página solo ve un aviso.
- Para no guardar qué busca cada reportero, la web no lleva registro de visitas.

## Publicarla

Ponla detrás de un proxy con HTTPS y que solo se llegue a ella por el proxy.

- **Declara el proxy en `COTEJO_PROXY`.** Sin eso, la web ve a todos los visitantes con la IP del proxy y les pone un solo límite; lo avisa en el registro. Es la IP con la que el proxy llega a la web: con Docker, la de su contenedor o la de la puerta de enlace de la red, que da `docker network inspect RED`.
- **El proxy debe agregar la IP del visitante al final de `X-Forwarded-For`**, o sustituir la cabecera. Caddy lo hace por omisión; en nginx es `$proxy_add_x_forwarded_for`. La web solo cree el último valor, y solo si la conexión viene de `COTEJO_PROXY`: lo que escriba el visitante no cuenta. Vale para un solo proxy; con una CDN delante, todos contarían como la CDN.
- No declares una red en la que haya otros: cualquiera que conecte desde ahí puede hacerse pasar por otra IP.
- **Apaga el registro de visitas del proxy**, o quítale los parámetros de la dirección. Si no, guardará las búsquedas. Mira también el de errores: si la web no responde, muchos proxies anotan ahí la IP y la dirección completa.
- Pon un `COTEJO_CONTACTO` que alguien atienda, y decide antes [cómo se atiende una petición](correcciones.md).

Después de publicarla, comprueba que `/medios` enseña las notas que esperas: `/salud` no mira la base.

Con PostgreSQL, conecta la web con un usuario que solo pueda leer. La web ya abre la base en modo de solo lectura; el usuario lo garantiza aunque la web tenga un fallo.
