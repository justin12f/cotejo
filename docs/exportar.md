# Exportar lo archivado

`cotejo exportar` saca a archivos los metadatos, los hashes y los lotes. El texto
de las notas **nunca** sale: es de quien lo publicó. Tampoco hay extractos.

    cotejo exportar jsonl  --salida notas.jsonl
    cotejo exportar csv    --salida notas.csv
    cotejo exportar cadena --salida cadena.json
    cotejo exportar atom   --salida carpeta/

Todos aceptan `--db` igual que los demás comandos. No reemplazan un archivo que
ya existe salvo con `--sobrescribir`, y cada archivo aparece entero o no aparece.
`atom` escribe dos (`historias.atom` y `ediciones.atom`): cada uno es atómico por
separado, no los dos juntos. La carpeta debe existir.

## Notas: JSONL y CSV

Una fila por nota (cada versión es una nota):

| Campo | Qué es |
| --- | --- |
| `id`, `url`, `fuente`, `titulo`, `autor` | de la nota |
| `fecha_declarada`, `visto_en` | la que dice el medio y cuándo la vio Cotejo |
| `texto_sha256` | SHA-256 del texto archivado, en UTF-8 |
| `version`, `versiones`, `primera_id` | versiones de la misma dirección |
| `original_id`, `tipo_enlace` | si es copia o parecida de otra |
| `historia` | tema al que se asignó (automático, puede equivocarse) |
| `estado` | `sellada`, `sin_sellar`, `alterada` (cambió tras sellarla) o `ilegible` |
| `hoja`, `lote`, `posicion` | hash sellado de la nota y dónde está |
| `lote_hash`, `lote_raiz`, `lote_sellado_en` | su lote |

Las notas selladas y luego borradas no salen aquí; sus hojas siguen en la cadena.

Los títulos, autores y direcciones vienen de la web. En el **CSV**, una celda que
empiece como una fórmula (`=`, `+`, `-`, `@`, tabulador o salto de línea) lleva
delante un apóstrofo, y se quitan los caracteres de control. Por eso el CSV es
para mirar: para comprobar hashes usa el JSONL, que no cambia nada. Sepáralo por
comas al abrirlo; con otro separador la protección no está garantizada.

## Atom

- `historias.atom`: historias con la nota más reciente primero. `--min-medios`
  (por omisión 2) y `--limite` (por omisión 50).
- `ediciones.atom`: versiones nuevas de una nota ya archivada, con el título y el
  hash de antes y de ahora. Una versión se guarda cuando cambia el texto: un
  cambio solo de título no se detecta, y un borrado tampoco sale aquí.

Solo se enlazan direcciones `http` y `https`. No se publica nada: son archivos.
Los identificadores usan los números de nota de tu base; si la rehaces, cambian.

## Comprobar sin la base

`cotejo/exportar/verificador.py` solo usa la biblioteca estándar de Python 3.12 o
posterior. Se puede copiar solo a otra máquina:

    python3 verificador.py --cadena cadena.json --notas notas.jsonl
    python3 verificador.py --prueba prueba.json            # de `cotejo prueba 12`
    python3 verificador.py --cadena cadena.json --hash HASH_PUBLICADO

Comprueba que cada lote dé su hash y su raíz, que enlace con el anterior, que
cada nota sellada dé su hoja con los datos exportados y que no falte ninguna.
Sale con 0 si todo cuadra y con 1 si no.

Qué **no** demuestra:

- Quien controla la base puede cambiar una nota y rehacer la cadena, o quitar
  los últimos lotes. Solo lo descubre un hash de lote publicado fuera (`--hash`).
- Las fechas son las que dice el archivo.
- `autor`, `historia`, enlaces y versiones no entran en el hash, ni tampoco los
  números de nota.
- No demuestra que el medio publicara eso ni que sea cierto.

`exportar cadena` se niega a escribir si los lotes están alterados; mira entonces
`cotejo verificar`.
