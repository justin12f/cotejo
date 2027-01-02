# Correcciones y retirada de datos personales

> **PROPUESTA, sin aprobar.** Nada de este documento está en vigor ni es un
> compromiso, y no es asesoría legal. Quien administra el proyecto debe
> aprobarlo o cambiarlo. Las [decisiones abiertas](#decisiones-abiertas) están al
> final.

Alcance: el archivo que opere el proyecto. Quien corre Cotejo por su cuenta es
responsable de su propia base. Corregir lo que dice un medio corresponde al medio:
Cotejo guarda lo que vio.

## Qué se puede pedir

1. **Error de Cotejo:** texto mal extraído, un aviso guardado como nota, medio o
   fecha equivocados, notas mal marcadas como parecidas o de la misma historia.
2. **El medio corrigió la nota:** que conste la versión corregida.
3. **Datos personales:** que se retire información sobre una persona.

## Cómo pedirlo

- **Errores (1 y 2):** abre un issue con la plantilla «Error en el archivo». Los
  issues son públicos.
- **Datos personales (3):** **no escribas los datos, ni la URL o el título que te
  identifiquen, en un issue.** Usa el
  [aviso privado](https://github.com/justin12f/cotejo/security/advisories/new) de
  GitHub, aunque esté pensado para fallos de seguridad: solo lo ven quienes
  administran el repositorio. También puedes abrir un issue con la plantilla
  «Retirada de datos personales», que solo pide un canal privado.

> **Decisión abierta:** el canal privado definitivo. El aviso privado de GitHub
> exige tener cuenta y no hay otro contacto publicado.

## Cómo se resolvería

1. Acusar recibo y localizar **todas** las versiones y copias.
2. Comprobar, sin pedir más datos de los necesarios, que la petición tiene base.
3. Decidir y explicar la decisión a quien pidió.
4. Si es un error de extracción, corregir el programa. La versión archivada no se
   reescribe: una captura posterior con otro texto queda como versión nueva.
5. Si se retira algo, hacerlo como se describe abajo y registrarlo.

## Borrar algo sellado: qué pasa de verdad

Cotejo no tiene ninguna orden para borrar ni para marcar una retirada. Lo que
sigue sale del código actual:

- **Borrar una nota sellada, o cambiar su URL, medio, título, texto o fechas, lo
  delata `verificar`** (salvo que se rehagan los lotes). Dirá «Nota #N: borrada
  después de sellarla» (o «alterada») y saldrá con código 1 **en adelante**.
- **No se debe «arreglar» rehaciendo los lotes.** Invalidaría los hashes
  publicados desde ese lote y sería justo la manipulación que el sello delata.
- Los lotes no se tocan: `sellar` sigue funcionando y `verificar --hash` aún
  confirma el lote, aunque el código de salida siga siendo 1.
- De la nota borrada queda su hash de hoja, sin texto en claro. Quien ya tenga
  esos datos puede comprobar que coinciden.
- **Las pruebas ya entregadas siguen siendo válidas** y llevan URL, medio y
  título (no el texto). No se pueden revocar.
- El autor no está sellado: vaciarlo no lo detecta `verificar`. Precisamente por
  eso debe registrarse igual.

### Registro público de retiradas

Para que una borrada legítima no se confunda con una manipulación, publicar junto
a los hashes, por cada retirada: id de la nota, número de lote, fecha y motivo en
categorías generales («datos personales», por ejemplo). **Sin** URL, título ni
nada que identifique. Así cada «borrada» de `verificar` tiene una entrada; una sin
entrada debe tratarse como manipulación. El registro es una declaración de quien
administra el archivo, no una prueba criptográfica.

### Pasos manuales (SQLite)

Con las rondas detenidas y tras anotar id y lote (`SELECT lote FROM hojas WHERE
id = N`). Repite para cada versión y cada copia. **Pruébalo antes en una copia.**

```sql
PRAGMA foreign_keys = ON;
PRAGMA secure_delete = ON;
BEGIN;
DELETE FROM comparaciones WHERE historia = N OR EXISTS
  (SELECT 1 FROM json_each(comparaciones.notas) WHERE value = N);
DELETE FROM extracciones  WHERE nota = N;
DELETE FROM temas   WHERE id = N OR historia = N;
DELETE FROM enlaces WHERE id = N OR original_id = N;
-- Solo si no quedan otras versiones de la URL:
DELETE FROM visitas WHERE url = (SELECT url FROM notas WHERE id = N)
  AND NOT EXISTS (SELECT 1 FROM notas o WHERE o.url = visitas.url AND o.id <> N);
DELETE FROM ausencias WHERE url = (SELECT url FROM notas WHERE id = N)
  AND NOT EXISTS (SELECT 1 FROM notas o WHERE o.url = ausencias.url AND o.id <> N);
DELETE FROM errores WHERE instr(mensaje, (SELECT url FROM notas WHERE id = N));
DELETE FROM notas   WHERE id = N;
COMMIT;
VACUUM;
```

Después, `cotejo agrupar` vuelve a colocar las notas que quedaron sin historia, y
`cotejo verificar` debe nombrar exactamente las retiradas.

- No borres las filas de `hojas` ni de `lotes`.
- No dejes una fila en `visitas` sin ninguna nota de su URL: la siguiente `ronda`
  dentro de las 48 horas puede fallar con `IndexError`.
- Borra o rota también las copias de seguridad. En Postgres aplican las mismas
  tablas, pero los pasos no se han probado y los restos pueden seguir en disco y
  en el registro de transacciones.

### La nota puede volver

No hay lista de exclusión. Si la URL sigue en el RSS, la siguiente `ronda` la
capturará otra vez con un id nuevo; también puede llegar desde otra URL u otro
medio. **Hace falta desarrollar esa exclusión antes de prometer una retirada.**
Quitar el medio de `fuentes.toml` lo evita para ese medio, a costa de todas sus
notas.

## Decisiones abiertas

- [ ] Aprobar, cambiar o descartar esta propuesta.
- [ ] Canal privado para peticiones de quien no tiene cuenta de GitHub.
- [ ] Quién decide y con qué criterios (interés público frente a la persona).
- [ ] Plazos de respuesta, si se ofrece alguno.
- [ ] Revisión legal según las leyes aplicables de protección de datos.
- [ ] Dónde se publican los hashes y el registro de retiradas.
- [ ] Desarrollar una orden de retirada con lista de exclusión.
