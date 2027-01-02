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

- **Correo (1, 2 y 3):** justinfranco.a12@gmail.com. No hace falta cuenta de GitHub.

Si quien administra el archivo define `COTEJO_CONTACTO`, ese contacto sale en todas
las páginas de la web y en `GET /api/contacto`.

> El contacto privado sin cuenta de GitHub es el correo de arriba.

## Cómo se resolvería

1. Acusar recibo y localizar **todas** las versiones y copias.
2. Comprobar, sin pedir más datos de los necesarios, que la petición tiene base.
3. Decidir y explicar la decisión a quien pidió.
4. Si es un error de extracción, corregir el programa. La versión archivada no se
   reescribe: una captura posterior con otro texto queda como versión nueva.
5. Si se retira algo, excluir primero la dirección, borrar como se describe abajo y
   registrarlo.

## Borrar algo sellado: qué pasa de verdad

`cotejo excluir` impide que una dirección se vuelva a capturar, pero no hay ninguna
orden para borrar. Lo que sigue sale del código actual:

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

Con las rondas detenidas, la dirección ya excluida y tras anotar id y lote (`SELECT lote FROM hojas WHERE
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

### Que la nota no vuelva

Si la URL sigue en el RSS, la siguiente `ronda` la capturaría otra vez con un id
nuevo. Para evitarlo, exclúyela **antes** de borrarla:

```sh
cotejo excluir 'https://medio.example/nota'           # una o varias
cotejo excluir --lista                                # hashes y fechas
cotejo excluir --quitar 'https://medio.example/nota'
```

- La ronda ya no la pide ni la guarda, tampoco en las revisitas. La orden dice qué
  notas siguen archivadas con esa dirección; no las borra ni las esconde.
- Da igual `http` o `https`, `www.`, la `/` final, los parámetros de rastreo y el
  fragmento. Otro subdominio (`m.`), otra ruta (`/amp`) u otros parámetros son otra
  dirección: exclúyelos aparte.
- **No reconoce el contenido:** la misma nota puede llegar desde otra URL u otro
  medio.
- La base guarda el SHA-256 de cada dirección, no la dirección. Quien ya la tenga
  puede comprobar que está. La orden que escribes sí puede quedar en el historial de
  tu terminal.
- Si restauras una copia anterior, se pierden las exclusiones posteriores: repítelas
  antes de la siguiente ronda.

## Decisiones abiertas

- [ ] Aprobar, cambiar o descartar esta propuesta.
- [x] Canal privado sin cuenta de GitHub: correo justinfranco.a12@gmail.com.
- [ ] Quién decide y con qué criterios (interés público frente a la persona).
- [ ] Plazos de respuesta, si se ofrece alguno.
- [ ] Revisión legal según las leyes aplicables de protección de datos.
- [ ] Dónde se publican los hashes y el registro de retiradas.
- [x] Lista de exclusión (`cotejo excluir`).
- [ ] Desarrollar una orden que borre.
