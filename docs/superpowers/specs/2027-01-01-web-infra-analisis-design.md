# Diseño: web, infraestructura y análisis de fuentes

Decidido sin revisión previa porque Justin pidió construir todo sin parar; todo se puede cambiar.

## Web y API (solo lectura)
- FastAPI + plantillas Jinja en el servidor, sin paso de compilación de JS. Extra opcional `web`.
- Páginas: inicio (historias recientes), búsqueda, historia (cronología y medios independientes), nota (versiones y qué cambió), medios, prueba descargable y comprobador. API JSON con lo mismo.
- Derechos de autor (pregunta abierta 6): por defecto solo título, medio, fechas, hashes, un extracto de hasta 300 caracteres, fragmentos cortos de lo cambiado y enlace al original. El texto completo nunca se sirve.
- Seguridad: solo GET salvo el comprobador, escucha en 127.0.0.1 por defecto, todo escapado, cabeceras CSP, límites de tamaño y paginación, sin scripts de terceros.
- Dice lo que el archivo vio, no qué es verdad.

## Infraestructura (para correr, no se despliega)
- Imagen Docker sin root, `compose.yaml` local con Postgres+pgvector, web y rondas periódicas; Ollama opcional.
- Unidades systemd de usuario para rondas, copia de seguridad y restauración probadas, CI de GitHub con las pruebas, guía de despliegue con costos marcados.
- Nada se publica ni se contrata. Proxy con TLS y dominio: lo decide Justin.

## Análisis de fuentes (IDEA.md 5 y 6), después de la web
- Sin IA: quién lo vimos primero, medios independientes, ediciones y borrados por medio.
- Con DeepSeek (opcional, apagado sin clave): extraer afirmaciones y agrupar disputas en crudo. Se prueba con un servidor falso; no se gasta dinero. Sin reputación por puntaje hasta que Justin defina cómo se comprueba un acierto.
