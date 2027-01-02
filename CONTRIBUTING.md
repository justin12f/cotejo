# Contribuir a Cotejo

Gracias por ayudar. Cotejo es un archivo verificable de noticias: lo que más
importa es que no diga más de lo que puede demostrar.

## Antes de empezar

- Errores y propuestas: abre un [issue](https://github.com/justin12f/cotejo/issues/new/choose).
  Para un cambio grande, abre el issue antes de escribir código.
- Fallos de seguridad: no abras un issue público; sigue [SECURITY.md](SECURITY.md).
- Datos personales o errores en notas archivadas: lee
  [docs/correcciones.md](docs/correcciones.md) antes de escribir nada en público.

## Entorno

Necesitas Python 3.12 o más nuevo.

```sh
git clone https://github.com/justin12f/cotejo.git
cd cotejo
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
pytest
```

Las pruebas no salen a internet. Las que usan Obscura se saltan si no está
instalado y las de Postgres se saltan sin `COTEJO_TEST_PG` (una base
**desechable**; ver [Pruebas](README.md#pruebas)). Para capturar notas de verdad
hacen falta además Obscura y, opcionalmente, Ollama
([Instalación](README.md#instalación)).

Para entender el código, empieza por [docs/arquitectura.md](docs/arquitectura.md)
y [docs/metodologia.md](docs/metodologia.md).

## Reglas del proyecto

1. **Trato con los sitios.** Cotejo se identifica, respeta `robots.txt`, pausa
   entre peticiones y no rodea bloqueos. No se aceptan proxies, disfraces de
   agente, cuentas para saltar muros de pago ni nada parecido. Toda petición a un
   medio pasa por `cotejo/cortesia.py`.
2. **El formato sellado es un contrato.** Cambiar qué entra en la hoja o en el
   lote (`cotejo/sello.py`) invalida lo ya sellado y las pruebas ya entregadas.
   Requiere un issue previo y una forma de seguir verificando lo anterior.
3. **Dos almacenes.** Lo que cambie en `cotejo/almacen/` debe funcionar en SQLite
   y en Postgres.
4. **Nada de promesas sin medir.** Una afirmación técnica en la documentación
   debe poder comprobarse en el código; una cifra, con su método y sus
   condiciones. Si una persona no revisó unas etiquetas, se dice.
5. **Sin datos reales en el repositorio.** No subas bases (`*.db`), textos de
   notas de medios, datos personales ni credenciales. Los datos de prueba de
   `tests/datos/` deben ser inventados.

## Pull requests

- Una rama por cambio, contra `master`.
- Todo cambio de comportamiento lleva su prueba; `pytest` debe pasar.
- El código, los comentarios y la documentación van en español, como el resto.
- Mensajes de commit cortos con prefijo, como en el historial:
  `feat: …`, `fix: …`, `docs: …`.
- Explica en el PR qué cambia, por qué y cómo lo comprobaste.

## Añadir un medio

Los medios están en [`fuentes.toml`](fuentes.toml). Antes de proponer uno,
comprueba que tiene RSS y que su `robots.txt` permite pedirlo, y prueba una
ronda corta con `cotejo ronda --limite 2 --fuentes RUTA` (con un archivo que solo
tenga ese medio y `COTEJO_DB` apuntando a una base de prueba).

## Licencia

Al contribuir aceptas que tu aportación se publique bajo la licencia
[MIT](LICENSE) del proyecto.
