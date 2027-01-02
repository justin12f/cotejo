# Diseño: capa 2 (agrupación por tema) y capa 3 (prueba de existencia)

Decidido sin revisión previa porque Justin pidió continuar sin parar; todo se puede cambiar.

## Capa 2: historias
- Cada nota con vector entra en la historia cuyo centroide le quede más cerca (coseno >= umbral de tema) y que haya tenido notas en los últimos 7 días; si ninguna, abre una historia nueva. Orden: el de captura.
- Una versión de una URL va a la historia de su primera versión; una copia o parecida, a la de su original.
- Vectores: los de la capa 1 (bge-m3), solo los del mismo modelo. Base vectorial: las tablas actuales (SQLite o Postgres+pgvector), sin servicio nuevo.
- Se guarda cuándo se asignó y con qué puntaje: el agrupamiento es una afirmación fechada, no una verdad. `agrupar --rehacer` lo recalcula.
- Medios independientes de una historia: las copias y parecidas cuentan como una sola (IDEA.md 6.3).
- Comandos: `agrupar`, `temas` (historias con 2 o más medios por defecto), `tema ID` (cronología). `ronda` agrupa al terminar.
- El umbral de tema se calibra con notas reales; los pares los etiqueta una IA y se dice así.

## Capa 3: prueba de existencia
- Hoja: SHA-256 del JSON canónico de {url, fuente, título, hash del texto, fecha declarada, visto_en en UTC}. El texto no se publica.
- Lote: árbol de Merkle (RFC 6962: prefijos 0x00 hoja, 0x01 nodo) sobre las hojas aún sin sellar. Cada lote encadena el hash del anterior. Solo se agrega.
- Comandos: `sellar`, `verificar` (recalcula todo desde las notas y detecta cambios o borrados), `prueba ID` (JSON autocontenido), `comprobar ARCHIVO` (sin base). `ronda` sella al terminar.
- Límite honesto: una cadena local solo prueba fechas ante terceros cuando su raíz se ancla fuera. Anclar (blockchain u OpenTimestamps) NO se hace: es público, irreversible y puede costar; lo decide Justin. `sellar` muestra el hash del último lote para anclarlo a mano.

## Fuera de alcance
Extracción de afirmaciones (DeepSeek, cuesta dinero), disputas, reputación, web y API.
