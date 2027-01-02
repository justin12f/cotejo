# Evaluación del agrupamiento en historias

**Resultado: no se cambió nada en `cotejo/agrupar.py`.** Hay una variante
prometedora (título y entradilla, más nombres propios), pero no pasó el criterio
fijado de antemano, y los datos son de un solo día.

## Qué se midió

- Una copia de la base de las dos primeras rondas: 305 notas, todas vistas el
  mismo día. La base no se publica; `evaluacion/etiquetas.json` solo lleva ids y
  una huella para no usarlo con otra base.
- **Las etiquetas las puso un agente de IA, no una persona**, leyendo título y
  principio de cada nota, sin ver el coseno. Criterio: mismo hecho o su
  seguimiento directo. Salen 29 historias (99 notas): 328 pares «misma», 324
  dudosos, que no cuentan, y 45 708 «distinta».
- El agente conocía la lista de historias mezcladas y los 30 pares de la
  calibración anterior. En 24 de esos 30 coincide; los otros 6 quedaron aquí como
  dudosos. Ninguno se contradice.

**Medida.** B-cubed por nota, sin contarla a ella misma. Precisión (P): de las
notas con las que quedó junta, qué parte es de su historia. Exhaustividad (R): de
las de su historia, con cuántas quedó. F1 las combina.

**Ajuste y prueba.** Las historias se reparten en dos mitades sin partir ninguna.
Umbral y variante se eligen en la de ajuste y se informan en la de prueba. Otros
200 sorteos repiten el proceso para ver cuánto depende del azar; no son
independientes, porque usan las mismas notas.

**Criterio de cambio**, guardado en git antes de ver resultados: ganar 0.05 o más
de F1 en la prueba, ganar en el 95 % de los otros sorteos, no perder precisión y
bajar la proporción de historias de varios medios que mezclan temas.

## Resultados

Se probaron 11 medidas de parecido, 3 reglas (centroide, media de los enlaces, el
peor enlace), 5 filtros (ninguno, fechas declaradas a 2 o 7 días, dos mínimos de
nombres propios en común) y 41 umbrales: 6765 combinaciones.

P, R y F1 son de la mitad de prueba. «Gana en»: sorteos en que supera a la actual,
eligiendo solo el umbral. «Mezcladas»: historias de 2 o más medios con algún par
«distinta», en todo el archivo.

| Parecido, regla y filtro | Umbral | P | R | F1 | Mezcladas | Gana en |
|---|---|---|---|---|---|---|
| **Actual: cuerpo, centroide** | 0.70 | 0.792 | 0.571 | 0.664 | 7 de 25 | |
| Título y 400 caracteres, centroide | 0.66 | 0.854 | 0.563 | 0.679 | 2 de 22 | 96/200 |
| Cuerpo y entradilla a partes iguales, centroide | 0.66 | 0.818 | 0.784 | 0.801 | 5 de 21 | 145/200 |
| Cuerpo, centroide, fechas a 7 días | 0.66 | 0.783 | 0.660 | 0.716 | 6 de 25 | 91/200 |
| Cuerpo, media de los enlaces | 0.66 | 0.827 | 0.513 | 0.633 | 8 de 30 | 41/200 |
| Cuerpo, el peor enlace | 0.66 | 0.923 | 0.522 | 0.667 | 6 de 34 | 54/200 |
| Solo nombres propios, centroide | 0.26 | 0.880 | 0.543 | 0.672 | 8 de 25 | 9/200 |
| Entradilla (70 %) y nombres (30 %), centroide | 0.52 | 0.893 | 0.891 | 0.892 | 3 de 22 | 196/200 |
| **Elegida en ajuste:** la anterior con mínimo de nombres 0.05 | 0.52 | 0.887 | 0.772 | 0.825 | 3 de 22 | 176/200 |

La elegida gana 0.16 de F1 en la prueba principal, pero repetir el proceso
completo (elegir entre las 6765) solo gana en **150 de 200** sorteos; hacían falta
190. **No se cumple el criterio.**

La misma variante sin filtro gana en 196 de 200. Señalarla es mirar la prueba
entre 165 familias, así que es una hipótesis para datos nuevos, no un resultado.

Otras lecturas:

- **Solo mover el umbral no basta**: reelegirlo gana en 74 de 200 sorteos. Es un
  intercambio. En el archivo entero, con 0.74 no queda ninguna historia mezclada
  (0 de 23), pero R baja de 0.645 a 0.506; con 0.68, F1 sube de 0.696 a 0.760 y
  siguen mezcladas 7 de 22.
- Cambiar el centroide por reglas de enlace no ayudó: parte las historias grandes.
- El filtro por fecha declarada, en general, tampoco ayudó. La ventana de 7 días
  por fecha de captura **no se puede evaluar** con notas de un solo día.
- La variante prometedora es sensible al umbral: F1 de 0.761, 0.879 y 0.793 con
  0.50, 0.52 y 0.54 (archivo entero). Sin las dos historias más grandes, a 0.52
  queda en 0.824 frente a 0.685 de la actual.
- Aun esa mezcla cosas: cambios laborales de enero con otras notas de Año Nuevo,
  dos asuntos de política israelí.

Las 7 mezclas de la actual no son las 9 del README: aquel recuento era a ojo y
aquí lo dudoso no cuenta.

## Límites

- Un día, 15 medios, 29 historias. Dos de ellas (21 y 11 notas) tienen 265 de los
  328 pares «misma».
- Las etiquetas se pusieron leyendo título y principio, justo lo que usa la
  variante prometedora: eso puede favorecerla.
- Los pesos 70/30 y los 400 caracteres se fijaron a ojo, sin explorarlos.
- Adoptarla pide más que otro valor por omisión: guardar un segundo vector por
  nota y las frecuencias de los nombres, que cambian con el archivo.

**Siguiente paso:** capturar varios días, que una persona etiquete una muestra y
comparar solo la actual con «entradilla y nombres, centroide, 0.52», sin volver a
buscar.

## Rendimiento con notas sintéticas

Intel Core Ultra 7 255H, SQLite en memoria (tmpfs, sin el costo del disco), una
ejecución por tamaño y otros procesos en marcha: son órdenes de magnitud. Vectores
al azar de 1024 números, 300 notas por día; 27 de cada 100 siguen a una historia.
«300 más» es añadir un día a un archivo ya procesado.

| Notas | `agrupar` todo | `agrupar` 300 más | Memoria |
|---|---|---|---|
| 300 | 0.3 s | 0.9 s | 81 MB |
| 1000 | 3.2 s | 2.5 s | 128 MB |
| 3000 | 25.6 s | 4.6 s | 220 MB |
| 5000 | 54.4 s | 4.6 s | 330 MB |
| 10 000 | 122.2 s | 4.6 s | 603 MB |

| Notas (sin vectores reales) | `sellar` todo | `sellar` 300 más | `verificar` |
|---|---|---|---|
| 10 000 | 0.09 s | 0.02 s | 0.10 s |
| 100 000 | 1.00 s | 0.20 s | 1.01 s |
| 300 000 | 2.65 s | 0.60 s | 2.85 s |

- El trabajo diario no crece con el archivo: solo se compara con las historias de
  la ventana de 7 días. Sí crece con las notas por día.
- `agrupar --rehacer` pasa de 60 segundos a partir de unas 5000 o 6000 notas. Es lo
  que una ronda espera por la base: más allá, **no lo uses con una ronda en
  marcha**. La memoria también crece con todo el archivo.
- El sellado no es un problema a estas escalas.

## Repetirlo

Con Ollama y una copia de la base (la herramienta solo la lee):

```sh
python -m evaluacion.comparar --db copia.db --cache /tmp/vectores.json
python -m evaluacion.comparar --db copia.db --cache /tmp/vectores.json --detalle
python -m evaluacion.rendimiento 1000 3000
python -m evaluacion.rendimiento 100000 --solo-sellar --dimension 1
```

La primera tarda unos 2 minutos e imprime las 165 familias; `--detalle` da la
tabla umbral por umbral. La caché guarda vectores y hashes, no texto.
