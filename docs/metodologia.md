# Metodología

Qué registra el archivo, qué puede demostrar y qué no. Las cifras y sus
condiciones están en el [README](../README.md); aquí no se añaden mediciones.

## Qué registra

De cada nota capturada: dirección, medio (el nombre puesto en `fuentes.toml`),
título, texto extraído, autor, fecha declarada (si la hay), cuándo la vimos y un
hash del texto.

- **Solo lo que estaba en el RSS** cuando alguien corrió una ronda.
- **Texto extraído automáticamente**, no la página: no se guardan el HTML, las
  imágenes ni los vídeos. La extracción puede perder partes o dejar restos.
- **Cuándo la vimos** es el reloj de la máquina que capturó. Es el orden que usa
  Cotejo.
- **Fecha declarada:** la extrae htmldate de metadatos, datos estructurados, la
  dirección o el cuerpo. Puede no ser la de publicación.

No se archiva nada si la página responde con error HTTP, redirige a otra página,
`robots.txt` no lo permite o el texto extraído tiene menos de 200 caracteres.

## Versiones: qué cambios se ven

Se guarda una versión nueva cuando cambia el **texto** respecto a la última
versión de esa URL (comparado en forma Unicode NFC y con los espacios
colapsados). Por tanto:

- un cambio **solo** de título, autor o fecha **no** queda registrado;
- las revisitas ocurren en las rondas, entre 6 y 48 horas después de la primera
  vez que se vio la URL. Un cambio posterior no se ve, y tampoco uno que se
  deshaga entre dos visitas;
- que una nota desaparezca solo se anota si una revisita responde 404 o 410 (ver
  [Análisis](analisis.md)); cualquier otro fallo de la revisita, también que
  redirija a otra página, queda solo en `errores`;
- un aviso, captcha o muro servido con estado 200 puede guardarse como si fuera
  el texto, y parecer un cambio del medio. Lee la versión antes de afirmar nada.

## Umbrales y sus límites

| Decisión | Valor | Límite |
|---|---|---|
| Texto mínimo | 200 caracteres | No distingue una nota de un aviso largo |
| Copia | mismo texto, otra URL | Una sola palabra distinta ya no es copia |
| Parecida | coseno ≥ 0.92, notas de los últimos 7 días, primeros 8000 caracteres | Marca reproducciones, pero también notas redactadas aparte |
| Historia | coseno ≥ 0.70 con el centroide, 7 días | Mezcla temas distintos y puede partir historias |
| Revisita | de 6 a 48 horas | Ver arriba |

Los umbrales de «parecida» e historia se revisaron con pares **etiquetados por un
agente de IA, no por una persona**, sobre notas de un solo día. El detalle y los
resultados están en [«Copia» y «parecida»](../README.md#copia-y-parecida) y en
[Historias](../README.md#historias-capa-2). Una segunda medición, con 29 historias
también etiquetadas por un agente, está en [evaluacion.md](evaluacion.md): no
justificó cambiar ningún valor. No hay una evaluación humana, ni una
tasa de error válida fuera de esa muestra.

«Medios independientes» es un conteo automático: una versión, copia o parecida no
suma el suyo. No comprueba propiedad común, agencias compartidas ni fuentes. Si
una nota no tuvo vector al capturarla, no se le busca parecida y el número puede
quedar inflado.

## Qué demuestra el sello

`cotejo sellar` mete las notas nuevas en un lote encadenado con el anterior.

**Sí demuestra** que una nota con esos datos (URL, medio, título, SHA-256 del
texto, fecha declarada y cuándo se vio) estaba en el lote de cierto hash. Si ese
hash se publicó **fuera**, en un sitio fechado que no puedas cambiar, que ya
existía en ese momento.

**No demuestra:**

- que el medio publicara ese texto: es lo que Cotejo vio y extrajo, capturado por
  quien corre la base, sin firma del medio ni de un tercero;
- que lo que dice sea cierto, ni quién lo publicó primero;
- las fechas escritas en el archivo (declarada, vista, sellado);
- que no haya más notas o versiones, o que no falte ninguna;
- nada sobre el autor, los enlaces entre notas ni las historias: no se sellan;
- el intervalo entre la captura y la publicación del hash: antes de publicarlo,
  quien controla la base puede cambiar lo que quiera.

## Qué detecta `verificar`

Recalcula las hojas desde las notas guardadas y nombra las alteradas y las
borradas, y comprueba los lotes. Sale con código 1 si algo cambió o no hay nada
sellado.

**No detecta** que alguien cambie notas y rehaga los lotes desde cualquiera de
ellos, ni que falten los últimos. Para eso:

```sh
cotejo verificar --hash HASH   # un hash publicado antes, fuera de la base
```

Confirma que la cadena aún contiene ese lote; cubre ese y los anteriores, no los
posteriores. Cotejo no publica hashes por su cuenta; anclarlos con OpenTimestamps
está preparado y apagado (ver [Anclaje](anclaje.md)).

> **Decisión abierta:** dónde y cada cuánto publicará el proyecto sus hashes.

## Cómo citar con cuidado

- Di «el archivo de Cotejo vio este texto el …», no «el medio publicó el …».
- Enlaza el original y lee la versión archivada completa.
- Presenta historias y parecidas como sugerencias automáticas.
- Para dar una prueba (`cotejo prueba ID`), indica dónde se publicó el hash
  **del lote de esa nota**.

## Texto de terceros

El texto de las notas es de sus autores. Se guarda para consulta local: no
publiques tu base.
