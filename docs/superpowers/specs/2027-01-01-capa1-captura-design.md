# Cotejo, capa 1: captura

Estado: **aprobado**. Fecha: 1 de enero de 2027.

## Intención
Que un reportero independiente pueda ver qué medios publicaron algo sobre un caso, cuándo lo vimos y qué cambió después. Primer caso: huachicol fiscal, en medios de México y en español.

## Objetivos
- Descubrir notas por RSS, descargarlas, limpiarlas, deduplicarlas y guardarlas.
- Conservar cada versión cuando una nota cambia.
- Instalarse con pocos comandos y sin DeepSeek.

## No son objetivos de esta capa
Extraer afirmaciones, reputación, disputas, blockchain, web pública, API, sitemaps.

## Anti-objetivos
- Depender de un servicio de pago.
- Saltarse robots.txt o los bloqueos de un medio (un 403 se respeta).
- Publicar el texto completo de las notas (pregunta abierta 6).

## Enfoques considerados
| Opción | A favor | En contra |
|---|---|---|
| A. Python + SQLite + embeddings locales | Fácil de instalar, poca memoria | Puede quedarse corta para la web pública |
| B. Python + Postgres + pgvector | Lista para web y API | Más pesada de instalar |
| C. Node + Puppeteer sobre Obscura | Más control de páginas difíciles | Segundo lenguaje para lo mismo |

**Elegido: combinar las tres** (decisión del autor). Costo asumido: dos bases de datos que probar y dos lenguajes que instalar.

Cómo se combinan (propuesta): un solo pipeline en Python con dos puntos intercambiables.
- **Almacén:** SQLite por defecto; Postgres + pgvector para el servidor.
- **Descargador:** Obscura por defecto, con `obscura mcp`; Node + Puppeteer solo en los medios que lo necesiten. (Nota del 1 de enero de 2027: antes decía `obscura fetch`, que no informa el estado HTTP.)

## Piezas
| Pieza | Hace | Recibe → entrega |
|---|---|---|
| fuentes (`fuentes.toml`) | Lista de medios: nombre, RSS, descargador | → lista |
| descubrir | Lee RSS y filtra URLs ya vistas recientemente | fuente → URLs |
| descargar | Baja la página respetando robots.txt | URL → HTML |
| limpiar | Quita menús y publicidad | HTML → título, texto, autor, fecha declarada |
| deduplicar | Hash del texto (idénticas) y embeddings (casi iguales) | nota → nueva, versión, copia o parecida |
| almacén | Guarda notas, versiones y parecidos | interfaz única, dos implementaciones |
| CLI | `cotejo ronda`, `cotejo buscar`, `cotejo historia` | |

## Reglas
- La fecha confiable es cuándo lo vimos; la declarada por el medio se guarda aparte.
- Una copia se guarda y se enlaza a la primera vista, no se descarta: es evidencia de quién publicó qué.
- Las notas recientes se vuelven a visitar para detectar cambios.
- Un medio que falla no detiene la ronda; el error queda registrado.
- Pocas peticiones simultáneas por sitio, con pausa entre ellas.
- DeepSeek: apagado por defecto. En esta capa solo se deja el punto de conexión.

## Orden de construcción
1. Pipeline completo con SQLite y Obscura.
2. Almacén Postgres + pgvector, con las mismas pruebas.
3. Descargador Puppeteer, cuando un medio concreto lo necesite.

## Criterios de éxito
- Una ronda sobre al menos 12 medios termina sin intervención.
- Una segunda ronda no duplica notas.
- `cotejo historia huachicol` lista en orden las notas del caso de dos o más medios.
- Se reporta tiempo y memoria por nota.

## Queda a criterio de quien construya
Librería de limpieza, modelo de embeddings (multilingüe, en CPU, elegido midiendo), umbral de parecido (ajustado con pares revisados a mano), frecuencia de las rondas.

## Medido hasta ahora
Obscura 0.3.0, un artículo de Pie de Página: 9.8 s y unos 200 MB de memoria máxima. Es una sola muestra, muy lejos de los ~51 ms de la documentación semilla, que no están verificados.

## Medios iniciales (RSS respondió el 1 de enero de 2027)
MCCI, Quinto Elemento Lab, Pie de Página, Contralínea, Aristegui Noticias, La Jornada, Excélsior, El Financiero, El Economista, Expansión Política, López-Dóriga, Infobae México (casa argentina), Zeta Tijuana, ZonaDocs, Lado B.
