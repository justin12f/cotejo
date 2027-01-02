# Seguridad

## Cómo reportar

Usa el reporte privado de vulnerabilidades de GitHub: en la pestaña **Security**
del repositorio, «Report a vulnerability»
([enlace directo](https://github.com/justin12f/cotejo/security/advisories/new)).

> **Decisión abierta:** al escribir esto, el reporte privado está **desactivado**
> en el repositorio y el botón no aparece. Quien lo administra debe activarlo
> (*Settings → Code security → Private vulnerability reporting*). Mientras tanto,
> abre un [issue](https://github.com/justin12f/cotejo/issues) que solo pida un
> canal privado, **sin ningún detalle** del fallo.

Incluye en el reporte privado la versión o el commit, cómo reproducirlo y qué
permite hacer. No adjuntes tu base ni datos de terceros; usa datos inventados.

No hay plazos de respuesta comprometidos ni programa de recompensas.

## Versiones

El proyecto está en la 0.1.0. Las correcciones se hacen sobre `master`; no se
mantienen versiones anteriores.

## Qué interesa

Cotejo procesa contenido que no controla (RSS, `robots.txt`, HTML, respuestas de
Obscura) y abre páginas de terceros en un navegador que ejecuta su JavaScript.
Por ejemplo:

- contenido hostil que ejecute código, escriba fuera de la base o haga que Cotejo
  pida cosas que no debería;
- formas de que `verificar` o `comprobar` den por bueno algo alterado, fuera de
  los límites ya documentados;
- que se filtren credenciales (por ejemplo, la conexión a Postgres).

## Límites conocidos, que no son vulnerabilidades

Están explicados en [docs/metodologia.md](docs/metodologia.md):

- quien controla la base puede rehacer la cadena de lotes; solo un hash publicado
  fuera lo delata;
- las fechas son las que dice la máquina que capturó;
- el autor, los enlaces entre notas y las historias no se sellan;
- un error de conexión a Postgres muestra una traza que puede incluir datos de la
  conexión.

Los fallos de Obscura, Ollama u otras dependencias se reportan a sus proyectos;
aquí interesa si la forma en que Cotejo los usa los agrava.

## Al ejecutar Cotejo

Córrelo con un usuario sin privilegios, no publiques tu base y pasa la conexión
de Postgres por `COTEJO_DB`, no por `--db`.
