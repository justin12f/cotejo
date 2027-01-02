# Descargador con navegador (opcional)

Cotejo baja las páginas con [obscura](../README.md). Para los pocos sitios que
obscura no logra pintar (necesitan JavaScript de un navegador completo) existe
`navegador`: Chrome manejado con Node y Puppeteer. Sin él Cotejo funciona igual;
no hace falta tener Node.

## Instalación

Hace falta Node 22.12 o posterior, Chrome o Chromium ya instalado y una copia
del repositorio (`node/` no viaja dentro del paquete de Python).

```sh
cd node
npm ci    # solo puppeteer-core, con versión fija; no descarga ningún navegador
```

Se usa el primero que haya de `google-chrome`, `google-chrome-stable`,
`chromium` o `chromium-browser`; para otro, `COTEJO_CHROME=/ruta/al/ejecutable`.

## Uso

Se activa medio por medio en `fuentes.toml`:

```toml
[[fuente]]
nombre = "Medio con JavaScript"
rss = "https://ejemplo.mx/feed"
descargador = "navegador"
```

Obscura es siempre lo primero: pon `navegador` solo tras comprobar que con
obscura las notas salen sin texto. No hay cambio automático de uno a otro, para
que un bloqueo a obscura no se intente por otro lado. Si a una fuente con
`navegador` le falta Node, las dependencias o Chrome, sus notas quedan como
errores de la ronda y no se pide nada por ellas.

## Reglas que cumple

Las mismas que `obscura`:

- robots.txt antes de abrir el navegador, y también para todo lo que pide la página.
- Las pausas de siempre entre páginas (2 s o el `Crawl-delay`) y 60 s como mucho.
- Se presenta como `cotejo/0.1`. Sin complementos de camuflaje:
  `navigator.webdriver` sigue diciendo que es un navegador automatizado.
- Un 401, 403, 429 o cualquier error se respeta: ni reintentos ni recargas. Un
  429 a una petición de la página al mismo sitio también cuenta.
- No resuelve CAPTCHA ni retos antibots, ni toca muros de pago.
- No sigue redirecciones ni navegaciones a otra dirección.

## Páginas hostiles

- El sandbox de Chrome queda encendido y cada página usa un perfil nuevo.
- Todo el tráfico de Chrome pasa por el mismo proxy local que usa obscura
  (`cotejo/salida.py`): solo direcciones públicas, y solo el sitio de la página y
  sus subdominios. Nada de terceros.
- Solo se piden el documento, los guiones y las llamadas `fetch`/XHR, por GET.
  Nada de imágenes, estilos, marcos, formularios, ventanas, workers ni
  WebSocket.
- Límites por página: 60 s, 100 peticiones, 200 conexiones, 50 MB de tráfico y
  5 MiB de HTML.
- Node y cada proceso de Chrome llevan el mismo tope de memoria de datos que
  obscura (1.75 GB). Es por proceso: juntos pueden usar más.

## Límites conocidos

- Un sitio que trae su texto con `POST` (algunos GraphQL) saldrá incompleto.
- Si el sitio carga su texto con guiones de otro dominio (un CDN), saldrá sin él.
- Dentro de una página, las peticiones no se espacian entre sí.
- Chrome manda además sus cabeceras `sec-ch-ua`, que dicen qué navegador es.

## Pruebas

`tests/test_navegador.py` no necesita Node. `tests/test_navegador_real.py` usa
Chrome contra un servidor en 127.0.0.1 y se salta si falta algo.
