# Cotejo

Archivo abierto de noticias de medios mexicanos. Sirve para que un reportero vea
qué medios publicaron algo sobre un caso, cuándo lo vimos y qué cambió después.

Tiene tres capas:

1. **Captura:** lee los RSS de los medios de [`fuentes.toml`](fuentes.toml), baja
   cada nota, la limpia, detecta repetidas y guarda sus versiones.
2. **Historias:** agrupa las notas que tratan de lo mismo.
3. **Prueba de existencia:** sella las notas en una cadena de hashes, para notar
   cambios y poder demostrar que una nota ya existía.

Además, cuenta qué medio vimos primero y qué notas editó o retiró cada uno
([docs/analisis.md](docs/analisis.md)).

Todo corre en tu máquina y no usa servicios de pago, salvo `cotejo extraer`: es
opcional, está apagado sin una clave de DeepSeek y, si lo usas, le manda texto de
las notas y cuesta dinero. `cotejo web` abre en tu máquina unas páginas y una API
para consultar el archivo, de solo lectura ([docs/web.md](docs/web.md)). Para
tenerlo funcionando solo, con rondas periódicas y copias, ve
[docs/despliegue.md](docs/despliegue.md).

Cotejo se identifica como `cotejo/0.1`, respeta `robots.txt` y no rodea
bloqueos: ante un 429, o tres 403 seguidos, deja de pedir notas a ese sitio
durante la ronda. El detalle está en [Trato con los sitios](#trato-con-los-sitios).

## Lo antiguo

`cotejo historico` recorre el sitemap de cada medio, de lo más nuevo a lo más viejo,
con las mismas pausas y `robots.txt` que las rondas, y sigue donde iba. En compose se
activa con `COTEJO_HISTORICO=1` en `.env` y corre entre una ronda y otra; se detiene
si quedan menos de `COTEJO_MIN_LIBRE` GB (20). Lo capturado así queda marcado: prueba
que la nota decía eso el día que se vio, no el día en que se publicó. No se revisita
ni se agrupa en historias. No hay archivo para Infobae, Expansión, La Jornada,
El Economista ni Quinto Elemento.

## Instalación

Probado en Linux x86-64. Necesita Python 3.12 o más nuevo.

### 1. Cotejo

```sh
git clone https://github.com/justin12f/cotejo.git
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
echo 'ec768f4ebe0148c32985e62114397a86974691e9f0364d14b24057aab4df1bdd  obscura-x86_64-linux.tar.gz' | sha256sum -c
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
como parecidas (las copias idénticas sí se detectan). El vector se calcula
después, en la siguiente `ronda` o `agrupar` con Ollama encendido.

## Uso

```sh
cotejo ronda --limite 20     # captura, agrupa y sella (20 notas nuevas por medio)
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
  6 o más sin visita, y guarda una versión nueva si el texto cambió. `cotejo ronda`
  hace una sola; para repetirla hay unidades de systemd y un compose
  ([docs/despliegue.md](docs/despliegue.md)).
- `cotejo excluir URL` impide que una dirección se vuelva a capturar
  ([docs/correcciones.md](docs/correcciones.md)).
- Los errores de captura, incluidos los fallos del extractor de texto, quedan en
  la tabla `errores`:
  `sqlite3 cotejo.db 'SELECT cuando, fuente, mensaje FROM errores'`.

### «Copia» y «parecida»

- **Copia:** otra URL con exactamente el mismo texto.
- **Parecida:** los vectores de los dos textos tienen un coseno de 0.92 o más
  (ventana de 7 días). Busca textos casi iguales, pero **no lo garantiza**: en la
  prueba marcó reproducciones y también notas redactadas aparte sobre el mismo
  hecho. Tampoco reúne una historia: muchas notas del mismo hecho quedan por
  debajo de 0.92; para eso está la capa 2.

Solo se comparan los primeros 8000 caracteres. El umbral se revisó con 20 pares
etiquetados por un agente de IA, **no por una persona**.

### Historias (capa 2)

```sh
cotejo agrupar               # calcula vectores y agrupa las notas que faltan
cotejo temas                 # historias con 2 o más medios independientes
cotejo tema 42               # su cronología; 42 es el id que da `temas`
cotejo agrupar --rehacer     # borra lo agrupado y lo calcula de nuevo
```

`ronda` ya agrupa al terminar. Cada nota con vector entra, en orden de captura, en
la historia cuyo centroide le quede más cerca, si el coseno llega a 0.70
(`--umbral`) y la historia tiene notas a 7 días o menos; si no, abre una. Las
versiones, copias y parecidas siguen a su original, y una copia o parecida **no
suma un medio independiente**. Como «parecida» marca a veces notas redactadas
aparte, el número de medios puede quedarse corto.

**Notas sin vector.** Si Ollama estaba apagado, la nota queda fuera de las
historias, salvo que siga a su original. Antes de agrupar, `ronda` y `agrupar`
calculan los vectores que falten en todo el archivo; tras 3 fallos seguidos lo
dejan para la próxima vez. «Sin vector» dice cuántas notas quedan así. A las
recuperadas ya no se les busca parecida: dos textos casi iguales cuentan entonces
como dos medios independientes, y el número de medios puede quedar inflado. Las
copias idénticas no dependen del vector.

**Al cambiar opciones:**

- Si agrupas con otro `--umbral`, dale el mismo a `ronda`: no se guarda, y las
  notas nuevas entrarían con 0.70.
- No uses `--rehacer` durante una ronda. En SQLite bloquea la base mientras
  calcula; si tarda más de 60 segundos, la ronda no puede guardar y se corta.
- Con otro modelo (`COTEJO_MODELO`) hay que recalcular los vectores de todo el
  archivo, y lo hace la siguiente `ronda` o `agrupar`: cuenta 1.5 s o más por nota.
  Si ninguna nota tiene vector del modelo nuevo, `--rehacer` avisa y no borra nada;
  si solo lo tienen algunas, las demás quedan sin historia hasta tenerlo.

Una historia es una **suposición automática, fechada y con puntaje**, no una
verdad: que dos notas compartan historia no dice que hablen del mismo hecho, ni
que un medio copiara a otro. Con el umbral de 0.70, en la prueba:

- Los 30 pares que lo calibraron los etiquetó un agente de IA, **no una persona**
  («mismo hecho o su seguimiento», sí o no) y marcó 7 como dudosos. Comparando el
  coseno de cada par con el umbral, 0.70 acertó 24 de 30; 0.60, 0.675 y 0.72, 22;
  0.65 y 0.75, 19. La ventaja de 0.70 es de dos pares, menos que los dudosos. Además
  es una aproximación: al agrupar se compara cada nota con el centroide, no con
  otra nota.
- De las 25 historias de dos o más medios, el mismo agente vio, sobre todo por los
  títulos, que 9 mezclaban cosas distintas: columnas sobre los retos de 2027 con
  notas de la presidencia del INE, detenciones de dos grupos criminales distintos,
  dos pleitos por anuncios electorales.
- Con 0.65 se encadenaron 33 notas de temas sin relación en una sola historia. Con
  0.75 esa mezcla casi desaparece, pero historias reales salen partidas.
- Son notas de **un solo día**. La ventana de 7 días y la deriva de una historia a
  lo largo de semanas no se han probado con notas reales.

Lee las notas antes de afirmar nada.

### Prueba de existencia (capa 3)

```sh
cotejo sellar                # mete en un lote las notas sin sellar y da su hash
cotejo verificar             # busca cambios o borrados en lo sellado
cotejo prueba 42 > p.json    # prueba de la nota 42
cotejo comprobar p.json      # la comprueba sin la base
```

`ronda` ya sella al terminar; si los lotes están alterados no sella nada y te manda
a `cotejo verificar`. Cada nota es una hoja (SHA-256 de dirección, medio,
título, hash del texto, fecha declarada y cuándo la vimos); cada lote es un árbol
de Merkle ([RFC 6962](https://www.rfc-editor.org/rfc/rfc6962)) que lleva el hash
del anterior. `verificar` recalcula todo desde las notas, dice qué nota se alteró
o se borró y sale con código 1. **El autor no se sella:** si cambia, no se nota.
La prueba no lleva el texto, solo su SHA-256.

**Cotejo no publica ningún hash por su cuenta.** La cadena vive en tu misma base:
quien la controle puede cambiar una nota y rehacer los lotes desde el suyo, o
quitar los últimos, sin que `verificar` lo note. Para que cuente ante terceros:

1. Tras sellar, copia el hash del lote (`sellar` lo repite aunque no haya nada
   nuevo) y publícalo **fuera**, donde quede fechado y no puedas cambiarlo.
2. Más tarde, `cotejo verificar --hash HASH` confirma que la cadena aún contiene
   ese lote. Cubre ese lote y los anteriores; de los posteriores no dice nada.

Quien solo tiene el archivo de una prueba necesita que se haya publicado el hash
**del lote de esa nota**: la prueba no incluye los lotes posteriores.

También está preparado, y apagado, anclar los lotes en Bitcoin con OpenTimestamps.
Solo publica si se lo confirmas y le das el servidor, no se puede deshacer y no se
ha probado con un servidor real. Lee antes [docs/anclaje.md](docs/anclaje.md).

Qué demuestra y qué no:

- Sí: que una nota con esos datos estaba en el lote de ese hash y, si el hash se
  publicó fuera, que ya existía en ese momento.
- No: las fechas escritas en el archivo (`visto_en`, la declarada y cuándo se
  selló son lo que dice tu máquina), que el medio la publicara, que lo que dice
  sea cierto, ni que no haya más notas o versiones.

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
  lo que pida `Crawl-delay` si es más, hasta 60. A un sitio que pida más de 60 no
  se le visita: queda un aviso en `errores`. Una redirección se sigue sin pausa, y
  el `robots.txt` de su destino se consulta después.
- Cada nota son dos peticiones de la página: una comprobación y la de Obscura.
- Obscura es un navegador: al abrir la página pide **por su cuenta**, seguidos y
  sin consultar `robots.txt`, sus guiones, estilos, imágenes y marcos. Todo va
  identificado como `cotejo/0.1` y solo llega al servidor de la página, sus
  subdominios o su dominio superior. Lo de terceros no se pide: si una página
  necesita un guion ajeno para mostrar el texto, ese texto falta.

### Topes

Lo que se baja no es de fiar, así que cada paso tiene un límite. Lo que lo pasa
queda en `errores` y la ronda sigue.

| Qué | Límite |
|---|---|
| Direcciones | Solo públicas, también en redirecciones; se ignoran los proxies del entorno |
| Una petición de Cotejo | 60 s en total |
| Un RSS | 5 MB y sus primeros 500 enlaces |
| Una página en Obscura | 60 s, 5 millones de caracteres, 200 conexiones, 50 MB de tráfico y unos 700 MB de memoria |
| Limpiar una página o leer un RSS | 30 s y 512 MB, en un proceso aparte |
| Un medio en una ronda | 200 intentos de notas nuevas y 30 min, más otros 30 min de revisitas |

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
pip install '.[dev,web]'      # sin `web` se saltan las pruebas de la web
pytest
```

No salen a internet. Las que usan Obscura lo prueban contra un servidor en
`127.0.0.1` y se saltan si no está instalado. Las de Postgres se saltan salvo que des una base **desechable**
con un usuario que pueda crear la extensión `vector`:

```sh
pip install '.[dev,web,postgres]'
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

### Historias y sellado

El mismo equipo, sobre una copia de la base de esas dos rondas (305 notas, todas
con vector, SQLite de 6 MB), sin red. Tres ejecuciones de cada comando.

| Comando | Duración | Memoria máxima |
|---|---|---|
| `agrupar`, 305 notas | 0.34–0.36 s | 67 MB |
| `temas`, `sellar`, `verificar` | 0.11–0.12 s | 51 MB |
| `prueba`, `comprobar` | 0.11–0.12 s | 49 MB |

`agrupar` dio 25 historias de dos o más medios independientes. La prueba de una
nota ocupó 2 kB. En una copia, cambiar el texto de una nota y borrar otra hizo que
`verificar` nombrara cada una.

Con 100 000 notas **sintéticas** de 3 kB, `sellar` tardó 0.76 s y `verificar`
0.78 s en SQLite (1.43 s y 1.06 s en Postgres). `agrupar` no se ha medido a esa
escala; es Python puro y su costo crece con el archivo.

## Medios en la prueba

`fuentes.toml` tiene ahora 21 medios. Esta prueba es anterior y se hizo con 15:
14 dieron notas en la primera ronda y ninguna página descargada quedó sin texto.
Después se quitó La Jornada y se añadieron siete medios regionales; de cada uno
se ha guardado una sola nota de prueba. El registro, con los medios que quedaron
fuera y por qué, está en [docs/fuentes.md](docs/fuentes.md).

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
| La Jornada | 0 | Respondió 403 a las notas; se respeta. Ya no está en la lista |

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
- El archivo guarda lo que Cotejo vio, no demuestra que sea cierto ni quién lo
  publicó primero. Sin un hash publicado fuera tampoco demuestra cuándo.
- El texto de las notas es de sus autores. Se guarda para consulta local: no
  publiques tu base.

## Licencia

[MIT](LICENSE).
