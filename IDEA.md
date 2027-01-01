# Cotejo

**Un archivo público y verificable de noticias.**

> Documento semilla de la idea (versión 0.4, 1 de enero de 2027).
> Es el punto de partida para construir el proyecto. Todo lo que dice aquí se puede cambiar; las partes marcadas como **pregunta abierta** todavía no están decididas.
> Nombre del proyecto: Cotejo, de cotejar (comparar) fuentes.

## Notas de versión

- **v0.4 (1 de enero de 2027):**
  - DeepSeek es **opcional**. El sistema base funciona sin él; es una mejora para extraer afirmaciones que se puede prender o apagar. El pipeline no depende de él.
  - **Obscura se integra primero**: el scraping es lo que más tiempo ahorra y es el núcleo. La parte cara (la IA) va opcional encima.
  - Licencia **MIT** (cierra la pregunta abierta 10).
  - Arranque en **México, en español**, rastreando **corrupción** (cierra la pregunta abierta 9).
- **v0.3:** versión de arranque.

## 1. Problema

Hoy una misma noticia aparece en decenas de medios, con cifras distintas, citas distintas y a horas distintas. Para un reportero independiente es difícil responder: ¿quién lo publicó primero?, ¿quién copió a quién?, ¿qué es hecho comprobable y qué es interpretación?, ¿alguien lo desmintió después?, ¿esta fuente suele acertar? Además, las noticias se editan o borran sin aviso, así que no queda prueba de lo que se dijo.

## 2. Visión

Una base de datos pública, abierta y enorme de noticias donde se vea: de dónde viene cada noticia; la línea del tiempo de cada historia; qué afirmaciones están respaldadas por varias fuentes independientes y cuáles no; dónde hay contradicciones; y una prueba a prueba de manipulación de que tal fuente dijo tal cosa en tal momento. El sistema NO da un veredicto masticado ("esto es verdad/falso"): da la evidencia para que el usuario decida. Es open source, hosteado y público; el código, el método y los datos deben poder revisarse. Meta de costo: que sea gratis, para operarlo y para quien lo use.

## 3. Para quién

Usuario principal: reporteros independientes y verificadores. Casos de uso: rastrear el origen de una noticia; ver la línea del tiempo; revisar el respaldo de una afirmación; ver las disputas en crudo; consultar el historial de una fuente; probar que algo se publicó aunque lo borren.

## 4. Las tres capas

1. **Captura y comprensión** (scrapear, limpiar y extraer afirmaciones): Obscura. DeepSeek es opcional.
2. **Agrupación por tema** (juntar noticias del mismo tema): embeddings + base vectorial.
3. **Prueba de existencia** (registro inmutable de "esta fuente, en esta fecha, dijo esto"): hashes + blockchain.

## 5. Marco verdadero/falso

No se etiqueta la noticia completa. Se separan: hecho duro (verificable), atribución (se compara contra la fuente primaria), e interpretación/opinión (no se juzga). Para cada hecho se muestra: cuántas fuentes independientes lo dicen (30 medios con el mismo cable = 1), quién lo dijo primero, si alguien lo desmintió, si hay fuente primaria, y cómo cambió con el tiempo.

## 6. Validación de fuentes

- **6.1** Reputación ganada SOLO por acierto comprobado, no por antigüedad ni tamaño (premiar antigüedad se descartó: reproduce el problema de medios grandes arriba e independientes abajo). El independiente bueno arranca parejo y sube rápido; un bot nunca sube. Repetir lo ya confirmado no es atinar. La cadena de pruebas (capa 3) hace el historial confiable.
- **6.2** Disputas en crudo: "estas fuentes dicen A, estas dicen B", sin esconder ni promediar.
- **6.3** Contra el abuso: contar fuentes GENUINAMENTE independientes, no cabezas. Señales de no-independencia: texto casi idéntico, enlaces solo entre sí, aparición el mismo mes, servidores compartidos. 50 caras de una mano = 1. Nadie recibe reputación de entrada (nace en ~cero); crear 50 cuentas no sirve.
- **6.4** Selección de fuentes: puerta abierta, sin filtro por tamaño ni antigüedad. La reputación filtra por detrás. Único filtro de entrada: técnico (sitio real, no spam ni malware).

## 7. Arquitectura de datos

**7.1 Scraping primero; la IA es opcional.**

1. Scrapear sin IA (RSS/sitemaps + Obscura + limpiador de HTML).
2. Limpiar el HTML localmente.
3. Deduplicar con hash del texto limpio (copias exactas) y embeddings (casi copias).
4. Con DeepSeek prendido (opcional): extraer afirmaciones solo de texto ya limpio y nuevo, con salida en JSON apretado.

Trucos con DeepSeek: aprovechar caché de entrada, procesar fuera de pico, medir tokens por nota/fuente.

Precios DeepSeek (**SIN VERIFICAR**, confirmar con página oficial): Flash entrada ~USD 0.075/millón, salida ~0.30/millón; fuera de pico ~mitad; caché de entrada ~2%.

Obscura (**NO verificado del todo**): navegador headless en Rust, JS con V8, se controla con Puppeteer/Playwright, ~10x más rápido que Chrome headless (~51 ms estáticas, ~84 ms con JS), ligero. Avisos: el modo sigiloso no es infalible (sitios duros pueden bloquearlo); su servidor no tiene cuentas de usuario, así que expuesto es un proxy abierto: solo local o detrás de token.

**7.2** Embeddings (locales si se puede) y base vectorial (pgvector/Qdrant/otra, por decidir); textos y metadatos en base relacional.

**7.3** Blockchain solo para hashes (no el texto): por costo, derechos de autor y poder borrar datos personales dejando la prueba. Agrupar hashes en árbol de Merkle y anclar la raíz cada cierto tiempo.

**7.4** Tensión honesta: "ordenar la cadena por parecido" no va (la cadena es 1D y de solo-agregar; los vectores son de cientos de dimensiones y el agrupamiento cambia). Propuesta: blockchain = prueba/inmutabilidad; base vectorial = cercanía por tema. A explorar: cadenas por historia; registrar el agrupamiento como afirmación fechada.

**7.5** Costos e infraestructura: pensado para correr en un VPS modesto y compartido. La API key de DeepSeek es opcional. Vigilar: RAM y disco, tope de gasto en la key y límites de uso en la API pública.

## 8. Flujo de una noticia

Detectar → descargar, limpiar y hashear → (si es nueva y DeepSeek está prendido) extraer → embedding y asignar a historia → comparar afirmaciones (coincide/contradice/primero) → actualizar disputas y reputación → hash al siguiente lote anclado → consultable en web y API.

## 9. Preguntas abiertas

1. Cómo acomodar cercanía por tema y blockchain.
2. Qué blockchain o servicio de sellado.
3. Umbrales concretos de independencia (la regla ya está decidida en 6.3).
4. "Quién lo dijo primero" según qué fecha (la confiable es cuándo lo vimos).
5. Qué cuenta como desmentido.
6. Cuánto texto se puede guardar/mostrar (derechos de autor, robots.txt).
7. Qué tan bien extrae el modelo.
8. Proceso público para reportar y corregir errores.
9. ~~Idiomas y países del inicio.~~ Decidido: México, español, tema corrupción.
10. ~~Licencia.~~ Decidido: MIT.
11. Financiamiento para mantenerlo gratis (PROBLEMA GRANDE abierto). Idea a explorar: cómputo distribuido de los usuarios (referencia estilo Unreal/Epic), con la tensión de confiar en cómputo ajeno.

Nota: sin DeepSeek todavía no está decidido cómo se obtienen las afirmaciones para comparar (secciones 5, 6 y 8).

## 10. Próximos pasos

Revisar juntos y cerrar decisiones urgentes; probar Obscura; confirmar precios de DeepSeek; MVP: 10-20 medios de México, en español, por RSS, sobre corrupción; construir capa 1 de punta a punta; capa 2; primera versión de disputas y reputación; capa 3 sencilla (registro de hashes de solo-agregar) y luego anclar en blockchain; web pública y API; preparar el kit de lanzamiento para que Justin lo publique a mano.
