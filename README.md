# Cotejo

Archivo abierto de noticias de medios mexicanos. Sirve para que un reportero vea
qué medios publicaron algo sobre un caso, cuándo lo vimos y qué cambió después.

Esta es la **capa 1, captura**: lee los RSS de los medios de
[`fuentes.toml`](fuentes.toml), baja cada nota, la limpia, detecta repetidas y
guarda sus versiones. Todo corre en tu máquina; no usa servicios de pago. No hay
web, API ni análisis de afirmaciones.

Cotejo se identifica como `cotejo/0.1`, respeta `robots.txt` y no rodea
bloqueos: ante un 429, o tres 403 seguidos, deja de pedir notas a ese sitio
durante la ronda. El detalle está en [Trato con los sitios](#trato-con-los-sitios).

## Instalación

Probado en Linux x86-64. Necesita Python 3.12 o más nuevo.

### 1. Cotejo

```sh
git clone <URL-del-repositorio> cotejo   # sustituye por la dirección real
cd cotejo
python3 -m venv .venv
. .venv/bin/activate
pip install .
```

### 2. Obscura (descarga las páginas)

[Obscura](https://github.com/h4ckf0r0day/obscura) es un navegador sin ventana,
con licencia Apache 2.0. Probado con la versión 0.3.0; para otras plataformas,
mira sus publicaciones.

```sh
curl -LO https://github.com/h4ckf0r0day/obscura/releases/download/v0.3.0/obscura-x86_64-linux.tar.gz
curl -LO https://github.com/h4ckf0r0day/obscura/releases/download/v0.3.0/SHA256SUMS
grep ' obscura-x86_64-linux.tar.gz$' SHA256SUMS | sha256sum -c
mkdir -p ~/.local/bin
tar -xzf obscura-x86_64-linux.tar.gz -C ~/.local/bin   # ~/.local/bin en tu PATH
obscura --version
```

### 3. Ollama y bge-m3 (detecta notas parecidas)

Instala [Ollama](https://ollama.com/download) y baja el modelo (1.2 GB):

```sh
curl -fsSL https://ollama.com/install.sh | sh
ollama pull bge-m3
```

Sin Ollama la captura funciona, pero las notas quedan sin vector y no se marcan
como parecidas (las copias idénticas sí se detectan).

## Uso

```sh
cotejo ronda --limite 20     # como mucho 20 notas nuevas por medio
cotejo buscar huachicol      # notas que contienen el texto
cotejo historia huachicol    # la cronología, con copias y parecidas
```

- Ejecuta `ronda` desde la carpeta del proyecto o indica `--fuentes RUTA`.
- La base es `cotejo.db` en la carpeta actual; cámbiala con la variable
  `COTEJO_DB`. Usa siempre la misma: una ruta equivocada crea una base vacía.
- `buscar` da las notas que contienen el texto en el título o el cuerpo
  (coincidencia literal: no distingue mayúsculas, pero sí acentos), de la más
  antigua a la más nueva según cuándo la vimos.
- `historia` busca igual y añade todas las versiones de cada nota que coincide,
  también las que ya no contienen el texto. Si hay más de una, las rotula
  «versión N de #id», con el id de la primera. Dice que el texto cambió, no qué
  cambió. Ninguno de los dos sabe si una nota trata del caso o solo lo menciona.
- Una ronda vuelve a visitar las notas vistas hace menos de 48 horas que llevan
  6 o más sin visita, y guarda una versión nueva si el texto cambió. No hay
  programador: las rondas las lanzas tú (cron, systemd).
- Los errores de captura, incluidos los fallos del extractor de texto, quedan en
  la tabla `errores`:
  `sqlite3 cotejo.db 'SELECT cuando, fuente, mensaje FROM errores'`.

### «Copia» y «parecida»

- **Copia:** otra URL con exactamente el mismo texto.
- **Parecida:** los vectores de los dos textos tienen un coseno de 0.92 o más
  (ventana de 7 días). Busca textos casi iguales, pero **no lo garantiza**: en la
  prueba marcó reproducciones y también notas redactadas aparte sobre el mismo
  hecho. Tampoco agrupa una historia: muchas notas del mismo hecho quedan por
  debajo de 0.92.

Solo se comparan los primeros 8000 caracteres. El umbral se revisó con 20 pares
etiquetados por un agente de IA, **no por una persona**.

### Qué no se guarda como nota ni como versión

Si el sitio responde con un error HTTP, o redirige a otra página (la portada, por
ejemplo), no se archiva nada y queda un error. Se acepta una redirección que solo
cambie `http` por `https`, el subdominio, la `/` final o los parámetros de
rastreo. Por eso un medio que cambie la dirección de una nota, o cuyo RSS use
enlaces cortos, aparece en `errores` y no en el archivo.

Lo que esto **no** detecta es un bloqueo, un captcha o un aviso servido con estado
200 en la dirección de la nota: si trae 200 caracteres o más, se guarda como si
fuera el texto. Revisa la versión antes de afirmar que un medio cambió algo.

### Trato con los sitios

- Antes de pedir un RSS o una nota consulta el `robots.txt` del servidor, una vez
  por ronda. Si no puede leerlo (salvo un 404), no pide nada.
- Entre el final de una petición a un servidor y la siguiente espera 2 segundos, o
  lo que pida `Crawl-delay` si es más, sin tope. Una redirección se sigue sin
  pausa, y el `robots.txt` de su destino se consulta después.
- Cada nota son dos peticiones de la página: una comprobación y la de Obscura.
- Obscura es un navegador: al abrir la página pide **por su cuenta**, seguidos y
  sin consultar `robots.txt`, sus guiones, estilos, imágenes y marcos, también a
  servidores de terceros. Todo va identificado como `cotejo/0.1`.

## Postgres (opcional)

SQLite basta para usarlo en una máquina. Para un servidor, Postgres con
[pgvector](https://github.com/pgvector/pgvector):

```sh
pip install '.[postgres]'
```

La extensión la crea una sola vez un superusuario, en la base de Cotejo:

```sql
CREATE EXTENSION vector;
```

Después basta un usuario normal, dueño de la base. Pasa la conexión por la
variable de entorno y no por `--db`: los argumentos de un proceso (y la
contraseña que lleven) los puede ver cualquiera que liste los procesos.

```sh
export COTEJO_DB='postgresql://usuario:contraseña@localhost/cotejo'
cotejo ronda
```

Un error de conexión muestra la traza de Python, que puede incluir datos de la
conexión: revísala antes de compartirla.

## Pruebas

```sh
pip install '.[dev]'
pytest
```

No salen a internet. Las que usan Obscura lo prueban contra un servidor en
`127.0.0.1` y se saltan si no está instalado. Las de Postgres se saltan salvo que des una base **desechable**
con un usuario que pueda crear la extensión `vector`:

```sh
pip install '.[dev,postgres]'
COTEJO_TEST_PG='postgresql://usuario:contraseña@localhost/pruebas' pytest
```

## Medido

1 de enero de 2027, Intel Core Ultra 7 255H (16 hilos), 30 GB de RAM, Ubuntu,
Obscura 0.3.0, bge-m3 en la GPU integrada. Dos rondas con `--limite 20`.

Estas cifras, y las de los medios, son **anteriores** a tres cambios: pausar entre
todas las peticiones, consultar `robots.txt` para los RSS y usar `obscura mcp` en
vez de `obscura fetch`. Después solo se ha hecho una ronda corta, el mismo día, con
`--limite 2`: 28 notas en 8 min 15 s (17.7 s por nota guardada), de los mismos 14
medios. La Jornada volvió a responder 403 y ninguno prohíbe su RSS en `robots.txt`.

| | Ronda 1 | Ronda 2 |
|---|---|---|
| Notas guardadas | 193 | 112 |
| Duración total | 38 min 1 s | 27 min 33 s |
| Segundos por nota guardada (total / notas) | 11.8 | 14.8 |
| `obscura fetch`, mediana por página | 7.3 s | 10.1 s |

El tiempo por nota incluye la descarga, la limpieza, el vector, las pausas y los
intentos fallidos. La red de cada quien lo cambia.

| Memoria máxima | |
|---|---|
| `obscura fetch`, una página (mediana / máximo) | 254–308 MB / 434 MB |
| Cotejo (Python) | 82 MB |
| Cotejo más Obscura a la vez | 501 MB |
| Ollama con el modelo en la GPU integrada | 328 MB de RSS, más 664 MB de modelo según `ollama ps` |
| Ollama solo en CPU | `llama-server` llegó a 3.1 GB de RSS |

| Vector de una nota (30 notas) | Mediana | p90 |
|---|---|---|
| GPU integrada | 1.5 s | 4.4 s |
| Solo CPU | 2.9 s | 7.9 s |

Método: la memoria es el pico de RSS de cada proceso (`VmHWM`, y la suma de
`VmRSS` para «a la vez»), leído de `/proc` cada 50 ms.

## Medios en la prueba

De los 15 de `fuentes.toml`, 14 dieron notas en la primera ronda. Ninguna página
descargada quedó sin texto.

| Medio | Notas (dos rondas) | Observaciones |
|---|---|---|
| Excélsior, El Financiero, El Economista, Expansión Política, Infobae México | 40 cada uno | |
| MCCI | 30 | Todo su RSS |
| López-Dóriga | 20 | |
| Zeta Tijuana | 12 | |
| Aristegui Noticias, ZonaDocs, Lado B | 10 cada uno | |
| Contralínea | 6 | Todo su RSS |
| Pie de Página | 4 | Respondió 429 (demasiadas peticiones), también al RSS en la ronda 2 |
| Quinto Elemento Lab | 3 | Su RSS traía páginas de prueba («Testing embed»); de cada una sale solo la entradilla, unos 500 caracteres |
| La Jornada | 0 | Respondió 403 a las notas; se respeta |

Ninguna URL quedó guardada dos veces. En esta muestra, «huachicol» salió en 7
notas de **dos** medios (MCCI y Expansión Política), varias solo de pasada.

## Límites

- Solo ve lo que está en el RSS cuando corres la ronda.
- Un medio puede bloquear o limitar; Cotejo no lo esquiva y esa nota falta.
- Dos peticiones por nota, aun con pausa, le parecen demasiado a algún sitio.
- La limpieza es automática: puede perder partes (contenido incrustado, tablas) o
  dejar restos del sitio. Un muro de pago con algo de texto se guarda tal cual.
- La fecha fiable es cuándo la vimos. La declarada se guarda aparte: en UTC si
  trae hora (sin zona, se toma como hora del centro de México) y solo como día si
  no la trae; una medianoche sin zona cuenta como día sin hora. Una fecha marcada
  como de modificación no se usa. Si la página no marca ninguna, puede salir de su
  dirección o de una fecha suelta en el cuerpo, y no ser la de publicación. En la
  ronda corta, una de 28 salió en el futuro: probablemente el medio escribió la
  hora UTC sin que la zona llegara a leerse.
- El archivo demuestra lo que Cotejo vio, no que sea cierto ni quién lo publicó
  primero.
- El texto de las notas es de sus autores. Se guarda para consulta local: no
  publiques tu base.

## Licencia

[MIT](LICENSE).
