# Plan: web, infraestructura y análisis

**Spec:** docs/superpowers/specs/2027-01-01-web-infra-analisis-design.md

## Global Constraints
- Español. Repo público: sin datos privados ni textos de notas reales.
- Sin push, sin publicar, sin desplegar, sin gastar dinero, sin anclar hashes.
- Las pruebas no salen a internet. SQLite y Postgres se comportan igual.

## Review Focus
- Contenido malicioso de un medio (HTML en título) nunca se ejecuta en la web.
- La web nunca entrega el texto completo, tampoco por la API ni por la diferencia de versiones.
- Base vacía o inexistente: la web responde, no la crea.
- El contenedor no corre como root ni expone puertos fuera de 127.0.0.1.
- Sin clave de DeepSeek, nada llama a la red.

## Tareas (en paralelo 1 y 2, cada una en su copia del repo)
### Task 1: Web y API (rama web)
### Task 2: Infraestructura (rama infra)
### Task 3: Unir ramas, prueba de punta a punta
### Task 4: Análisis de fuentes sin IA y DeepSeek opcional
### Task 5: Revisión final de todo y README
