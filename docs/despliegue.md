# Poner a correr Cotejo

Cómo tener Cotejo funcionando solo **en tu máquina**: rondas periódicas, web y
copias. Nada de esto lo publica en internet; lo que falta para eso está en
[Pendiente](#pendiente-para-publicarlo).

Hay dos formas. No uses las dos sobre la misma base: cada una tiene su candado.

| | systemd de usuario | Docker compose |
|---|---|---|
| Base | SQLite (o tu Postgres) | Postgres con pgvector |
| Ollama | el de tu máquina | opcional, en su contenedor |
| Para | una laptop o PC | una máquina encendida siempre |

## Docker compose

```sh
install -m 600 .env.example .env
sed -i "s/^\(POSTGRES_PASSWORD\|COTEJO_PG_CLAVE\)=$/&$(openssl rand -hex 24)/" .env
docker compose up -d --build
docker compose logs -f rondas
```

La web queda en <http://127.0.0.1:8000>. **La primera ronda empieza enseguida** y
pide páginas a los medios de `fuentes.toml`; las siguientes, 6 horas después de
terminar la anterior. Hasta que esa ronda crea la base, la web responde 503.
Intervalo, límite y puerto se cambian en `.env`, y también los
[ajustes de la web](web.md#arrancarla).

El comando de arriba pone la misma clave en las dos líneas; si las quieres
distintas, escríbelas a mano. Git ignora `.env`. Compose mete la clave en el
entorno de los contenedores: la ve quien pueda usar Docker en esa máquina.

Otros comandos, dentro del contenedor de rondas:

```sh
docker compose exec rondas cotejo temas
docker compose exec rondas ronda.sh     # una ronda ahora; sale con 75 si hay otra
```

`docker compose down` conserva los datos; con `--volumes` **los borra**.

### Ollama

Sin Ollama, las notas quedan sin vector y no se agrupan en historias. Para tenerlo
(la imagen se baja en 3.5 GB y el modelo en 1.2 GB):

```sh
docker compose --profile ollama up -d
docker compose exec ollama ollama pull bge-m3
```

Usa solo el procesador. Las notas que ya estaban reciben su vector en la siguiente
ronda. Cotejo busca Ollama en `127.0.0.1`, así que este contenedor comparte la red
del de rondas: si `rondas` se reinicia por su cuenta, reinicia también `ollama`
(`docker compose --profile ollama restart ollama`). El Ollama que tengas instalado
fuera de Docker no se alcanza desde los contenedores.

### Memoria y procesador

Cada servicio tiene un tope fijo y sin memoria de intercambio. Se cambian en `.env`:

| Servicio | Memoria | Procesadores | Variables |
|---|---|---|---|
| Ollama (opcional) | 2.25 GB | 1 | `COTEJO_MEM_OLLAMA`, `COTEJO_CPU_OLLAMA` |
| Rondas | 1.25 GB | 1 | `COTEJO_MEM_RONDAS`, `COTEJO_CPU_RONDAS` |
| Postgres | 768 MB | 0.5 | `COTEJO_MEM_POSTGRES`, `COTEJO_CPU_POSTGRES` |
| Web | 384 MB | 0.5 | `COTEJO_MEM_WEB`, `COTEJO_CPU_WEB` |

Suman 4.6 GB, o 2.4 GB sin Ollama. Son topes, no lo que se usa siempre. Construir
la imagen gasta aparte. Un comando con `docker compose run rondas` es otro
contenedor, con su propio tope.

En rondas, una página que acapara memoria hasta que Obscura la abandona llevó el
contenedor a 841 MB.

Medido el 1 de enero de 2027 en un Intel Core Ultra 7 255H, con 2.5 GB para Ollama
(no se ha medido con los 2.25 de ahora): el vector de un texto de 8000 caracteres,
el máximo que se envía, tardó de 8.1 a 8.9 s (cuatro textos). Ollama llegó a ese
tope y el sistema recuperó memoria de archivos sin cerrarlo; 1.5 GB no eran
recuperables. Con un procesador más lento tardará más: Cotejo
espera 120 s por vector y después deja la nota pendiente.

### Qué está cerrado

- Cotejo corre como usuario 10001, sin privilegios y con el sistema de archivos de
  solo lectura. Su usuario de Postgres no es superusuario.
- Solo la web publica un puerto, y solo en `127.0.0.1`. Postgres no publica
  ninguno ni tiene salida a internet; la web tampoco tiene salida.
- Python, Postgres, Ollama, Obscura y las bibliotecas de Python van fijados por su
  suma SHA-256.

## systemd de usuario

Necesita la instalación del README en `.venv`, y Obscura en `~/.local/bin`. Las
unidades suponen que el proyecto está en `~/cotejo`; el `sed` lo cambia por la
carpeta actual. Ejecútalo desde la carpeta del proyecto:

```sh
mkdir -p ~/.config/systemd/user
for unidad in despliegue/systemd/*; do
  sed "s|%h/cotejo/|$PWD/|; s|=%h/cotejo\$|=$PWD|" "$unidad" \
    > ~/.config/systemd/user/"$(basename "$unidad")"
done
systemctl --user daemon-reload
systemctl --user enable --now cotejo-ronda.timer cotejo-copia.timer
```

- Ronda cada 6 horas, con hasta 30 minutos de azar. Si la máquina estaba apagada,
  hace una al volver: puede empezar al activar el temporizador. Copia diaria a las
  4:30.
- `systemctl --user list-timers` y `journalctl --user -u cotejo-ronda`.
- Solo corren con tu sesión abierta, salvo que actives
  `loginctl enable-linger`.
- Los ajustes van en `~/.config/cotejo/cotejo.env` (créalo con permisos 600), uno
  por línea, como `COTEJO_LIMITE=20`. Si pones `COTEJO_DB`, usa una ruta completa
  y la misma para las copias. `COTEJO_MAX_SEGUNDOS` no debe pasar de 4 horas.

Para quitarlo: `systemctl --user disable --now cotejo-ronda.timer cotejo-copia.timer`
y borra los cuatro archivos.

## Una ronda a la vez

`ronda.sh` toma un candado: si otra ronda lo tiene, no empieza y sale con código
75. Una ronda de más de 3 horas (`COTEJO_MAX_SEGUNDOS`) se corta; lo ya guardado
queda. El candado no cubre un `cotejo ronda` lanzado directamente: usa `ronda.sh`.

## Copias y restauración

```sh
despliegue/copia.sh sqlite       # o compose
despliegue/restaurar.sh sqlite ~/.local/share/cotejo/copias/cotejo-FECHA.db.gz

docker compose stop rondas
despliegue/restaurar.sh compose ~/.local/share/cotejo/copias/cotejo-FECHA.dump
docker compose start rondas
```

- Van a `~/.local/share/cotejo/copias` (`COTEJO_COPIAS`), con su suma SHA-256. Se
  conservan las 14 últimas de cada tipo (`COTEJO_COPIAS_MAX`); las anteriores se
  borran. Se pueden hacer durante una ronda.
- **Están en el mismo disco.** Si se pierde el disco se pierden las dos cosas:
  copia la carpeta a otro lado. Llevan el texto completo de las notas, que es de
  sus autores: no las publiques.
- Restaurar comprueba la copia, la abre aparte y solo entonces la cambia por la
  actual. **La anterior no se borra:** queda como `cotejo.db.antes-FECHA` o como la
  base `cotejo_antes_FECHA`. Bórrala tú cuando estés conforme.
- Restaura solo copias tuyas: la de Postgres se ejecuta como superusuario, y la
  suma detecta un archivo dañado, no uno cambiado a propósito.
- Volver a una copia quita los lotes sellados después. Si publicaste el hash de uno
  de ellos, `cotejo verificar --hash` ya no lo encontrará.
- Si has anclado lotes, la copia lleva sus recibos (tabla `anclajes`); los
  posteriores a la copia siguen en la base anterior. No la borres sin sacarlos:
  un recibo perdido no se puede volver a pedir.
- Para otro servidor de Postgres, usa `pg_dump` y `pg_restore` directamente.

Prueba de vez en cuando que tus copias sirven. En una base aparte, sin tocar la
tuya:

```sh
COTEJO_DB=/tmp/ensayo.db despliegue/restaurar.sh sqlite COPIA.db.gz
```

## Capturar lo antiguo

Con `COTEJO_HISTORICO=1` en `.env`, el servicio `rondas` usa la espera entre una
ronda y otra para `cotejo historico`. Va despacio: las mismas pausas por medio y
`robots.txt`. Se detiene si quedan menos de `COTEJO_MIN_LIBRE` GB (20).

- El archivo ocupa disco (unos 20 KB por nota, 20 a 30 GB por millón) y cada copia
  diaria lo repite: baja `COTEJO_COPIAS_MAX` antes de activarlo.
- Por dónde va queda en `/estado/historico.json`. Si lo borras, relee los mapas pero
  no vuelve a pedir las notas que ya están.
- Al actualizar desde una versión anterior, la web avisa de base antigua hasta que
  la primera ronda agrega la columna nueva.

## Comprobar todo

```sh
despliegue/prueba-local.sh
```

Construye la imagen y levanta otro proyecto de compose con un medio inventado y sin
salida a internet. Comprueba que la imagen no llega a la red
interna, hace una ronda real con Obscura (con un permiso que solo existe en esa
prueba), comprueba el candado y la web,
copia, daña la base, restaura, y restaura otra vez en un Postgres vacío. Al
terminar borra lo que creó. Con `COTEJO_SIN_WEB=1` se salta la web.

GitHub Actions corre lo mismo y todas las pruebas de Python, también con Postgres.

## Subir de versión

- **Python, Postgres, Ollama:** cambia juntas la etiqueta y la suma
  (`docker buildx imagetools inspect IMAGEN:ETIQUETA`) en `Dockerfile`,
  `compose.yaml` y `.github/workflows/pruebas.yml`. Otra versión **mayor** de
  Postgres no abre el volumen de la anterior: copia antes y restaura en uno nuevo.
- **Obscura:** la versión y las sumas de su `SHA256SUMS`, en `Dockerfile` y en
  `pruebas.yml`.
- **Bibliotecas de Python:** van en `despliegue/restricciones.txt` con sus sumas. Se
  regenera con [uv](https://docs.astral.sh/uv/) y los comentarios del principio se
  vuelven a poner a mano:

  ```sh
  echo 'setuptools==84.2.1' | uv pip compile pyproject.toml - --extra web --extra postgres \
    --universal --python-version 3.13 --generate-hashes --no-annotate --no-header \
    --output-file despliegue/restricciones.txt --upgrade
  ```

  GitHub Actions falla si alguna tiene un fallo de seguridad conocido (`pip-audit`);
  puede pasar sin que nadie haya cambiado nada.

Después corre `despliegue/prueba-local.sh`.

Si una versión de Cotejo cambia la base, la web responde 503 hasta que otra orden la
abra para escribir: `docker compose exec rondas cotejo temas`. Haz antes una copia.

## Pendiente para publicarlo

Este repositorio no trae nada de esto: lo decide y lo prepara quien publique su
archivo.

| Falta | Qué hay que decidir | Costo (**sin verificar**) |
|---|---|---|
| Servidor | Proveedor y país. Sin Ollama, 2 GB de RAM; con Ollama, 8 GB. Es un cálculo a partir de lo medido en el README, no una prueba | 5 a 25 USD al mes |
| Dominio | Nombre y a nombre de quién | 10 a 20 USD al año |
| TLS y proxy | Cuál. Debe ser lo único abierto a internet y declararse en `COTEJO_PROXY`; el límite de peticiones ya lo trae la web ([guía](web.md#publicarla)) | Certificado gratis con Let's Encrypt |
| Copias fuera del servidor | Dónde, cifradas y quién guarda la clave | 1 a 5 USD al mes |
| Avisos | Quién se entera si una ronda o una copia falla. Hoy solo queda en los registros | Hay opciones gratis |
| Quejas y datos personales | Qué contacto va en `COTEJO_CONTACTO` y [cómo se atiende una petición](correcciones.md) | Asesoría legal: sin estimar |

Los montos son órdenes de magnitud escritos de memoria, sin consultar precios:
compruébalos antes de decidir.

Antes de abrirlo, además: no publiques el puerto de la web sin un proxy delante, y
revisa que la web muestre solo extractos.
