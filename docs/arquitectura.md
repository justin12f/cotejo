# Arquitectura

Cotejo es un programa de línea de comandos en Python que corre en una máquina.
Cada orden abre la base, trabaja y sale. La excepción es `cotejo web`, que atiende
consultas hasta que la detengas. Las rondas periódicas las lanzan systemd o Docker
([despliegue](despliegue.md)).

```mermaid
flowchart TD
    F["fuentes.toml"] --> D["descubrir: enlaces del RSS"]
    D --> O["descargar: página con Obscura"]
    C["cortesia: robots.txt, pausas, identificación"] -.-> D
    C -.-> O
    O --> L["limpiar: texto, título, autor, fecha"]
    L --> U["deduplicar: igual, versión, copia, parecida o nueva"]
    E["embeber: Ollama local, bge-m3"] -.-> U
    U --> B[("Almacén: SQLite o Postgres")]
    B --> A["agrupar: historias"]
    A --> B
    B --> S["sello: lotes con árbol de Merkle"]
    S --> B
    S --> H["hash del lote: se publica fuera, solo si tú lo haces"]
    S --> P["prueba en JSON: se comprueba sin la base"]
```

## Una ronda

`cotejo ronda` (en `ronda.py`) hace esto:

1. Anota qué URL toca volver a visitar: las vistas por primera vez hace menos de
   48 horas y sin visita desde hace 6 horas o más.
2. Por cada medio, en orden: lee su RSS, hace esas revisitas y baja los enlaces
   que aún no están archivados (hasta `--limite` notas nuevas).
3. Limpia cada página, la clasifica, calcula su vector y la guarda.
4. Calcula los vectores que falten en todo el archivo.
5. Agrupa en historias.
6. Sella lo nuevo.

Un error en una nota o en un medio se anota en la tabla `errores` y la ronda
sigue. Un 429, tres 403 seguidos o pedir más de 60 segundos entre peticiones
cierran ese sitio durante la ronda. Cada medio tiene también un tope de intentos y
de tiempo ([topes](../README.md#topes)).

## Módulos (`cotejo/`)

| Módulo | Qué hace |
|---|---|
| `cli.py` | Órdenes y salida por pantalla |
| `ronda.py` | Orquesta una ronda |
| `fuentes.py` | Lee `fuentes.toml` |
| `descubrir.py` | Enlaces del RSS; quita rastreo (`utm_*`, `fbclid`, `gclid`) y fragmento |
| `cortesia.py` | `robots.txt` (RFC 9309), pausas y agente `cotejo/0.1` |
| `red.py` | Conexiones solo a direcciones públicas, con un plazo total |
| `descargar.py` | Comprueba la URL y pide la página con `obscura mcp` |
| `navegador.py` | Alternativa a Obscura con Chrome, opcional ([detalle](navegador.md)) |
| `salida.py` | Proxy local por el que sale el navegador: solo llega al sitio de la página |
| `aislar.py` | Corre la limpieza y la lectura del RSS aparte, con tope de tiempo y memoria |
| `limpiar.py` | Extrae con trafilatura y htmldate; calcula el hash del texto |
| `deduplicar.py` | Compara con lo archivado |
| `extracto.py` | El principio de un texto que se puede enseñar y en el que busca la web |
| `exclusion.py` | Reconoce una dirección excluida, escrita de cualquier forma |
| `embeddings.py` | Vectores con Ollama en `127.0.0.1`, sin proxies |
| `agrupar.py` | Historias por coseno con el centroide |
| `sello.py` | Lotes, verificación y pruebas |
| `modelos.py` | `Fuente` y `Nota` |
| `analisis/` | Qué medio vimos primero, ediciones y desapariciones; disputas con DeepSeek, opcional ([detalle](analisis.md)) |
| `anclaje/` | Anclar lotes con OpenTimestamps; apagado ([detalle](anclaje.md)) |
| `exportar/` | Metadatos, hashes y lotes a archivos, y un comprobador aparte ([detalle](exportar.md)) |
| `web/` | Páginas y API de solo lectura, sin el texto completo ([detalle](web.md)) |
| `almacen/` | Interfaz (`base.py`) y sus dos versiones: `sqlite.py`, `postgres.py` |

## Datos

| Tabla | Contiene | ¿Sellada? |
|---|---|---|
| `notas` | Una fila por versión: URL, medio, título, texto, autor, fechas, hash, vector | URL, medio, título, texto (su SHA-256), fecha declarada y cuándo se vio |
| `visitas` | Primera y última visita de cada URL | No |
| `enlaces` | Qué nota es copia o parecida de otra | No |
| `temas` | En qué historia está cada nota | No |
| `errores` | Fallos de captura; el mensaje puede incluir URL | No |
| `ausencias` | Cuándo una URL archivada respondió 404 o 410, y si volvió | No |
| `extracciones` | Citas de cada nota que señaló DeepSeek, y los tokens usados | No |
| `comparaciones` | Disputas de cada historia que señaló DeepSeek | No |
| `exclusiones` | SHA-256 de las direcciones que no se vuelven a capturar, y desde cuándo | No |
| `lotes` | Hash anterior, raíz, número de notas y fecha de sellado | Es la cadena |
| `hojas` | Id y hash de cada nota sellada y su lugar | Es la cadena |
| `anclajes` | Recibos de los lotes anclados; uno perdido no se puede volver a pedir | No |

Con Postgres, `notas` guarda además el título y el texto en minúsculas
(`titulo_plegado`, `texto_plegado`) y el extracto (`extracto_plegado`) para buscar, y
el vector usa pgvector.

## El sello

Cada hoja es `SHA-256(0x00 || JSON canónico de los datos sellados)`; cada nodo,
`SHA-256(0x01 || izquierda || derecha)`, como en RFC 6962. El hash de un lote
cubre su número, el hash del lote anterior, la raíz, cuántas notas tiene y cuándo
se selló. Una prueba (`cotejo-prueba-1`) lleva los datos de la nota, su posición,
el camino hasta la raíz y el lote.

## Dependencias externas

- **Obscura**: navegador sin ventana, como programa aparte. Necesario para capturar.
- **Ollama** con `bge-m3`: opcional. Sin él no hay «parecidas» ni historias
  nuevas, salvo para las notas que siguen a su original.
- **DeepSeek**: opcional y de pago. Solo lo usa `cotejo extraer`, y solo con
  `DEEPSEEK_API_KEY`; recibe el título y el texto de las notas que compara.
- **OpenTimestamps**: opcional (`cotejo[anclaje]`) y apagado. Solo lo usan
  `cotejo anclar`, si se confirma, y `cotejo anclajes --completar`.
- **FastAPI, Jinja y Uvicorn**: opcionales (`cotejo[web]`), para `cotejo web`.
- **Postgres** con pgvector: opcional.
