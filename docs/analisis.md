# Análisis de las fuentes

Qué hizo cada medio, según lo que vio el archivo. Hay dos partes: una sin IA, que
siempre funciona, y otra con DeepSeek, **apagada mientras no pongas una clave**.
Ninguna dice qué es verdad ni puntúa a los medios.

## Sin IA

```sh
cotejo origen 42             # qué medio vimos primero en la historia 42
cotejo medios                # ediciones y desapariciones de cada medio
cotejo cambios "Un medio"    # cuáles fueron, con fecha
```

- **Primero** es el medio cuya nota vio antes este archivo, no el que publicó
  antes. Una ronda recorre los medios uno tras otro, en el orden de `fuentes.toml`:
  entre dos notas captadas en la misma ronda, el orden no significa nada.
- **Independiente** se cuenta como en `temas`: una copia o parecida no suma. Un
  medio sale como no independiente si todo lo suyo en esa historia lo es.
- **Edición:** al volver a visitar la nota, el texto era otro. Puede ser una
  corrección, una actualización, un resto del sitio o un aviso servido con estado
  200. Un cambio solo de título no se detecta.
- **Desaparecida:** una nota archivada respondió 404 o 410, y seguía así la última
  vez que se miró. Si vuelve a dar texto, pasa a «volvió». Un 403, un 429 o un
  error del servidor no cuentan; tampoco que redirija a la portada, que es otra
  forma común de retirar una nota: eso solo queda en la tabla `errores`.
- Una nota solo se revisa durante sus **primeras 48 horas**, con 6 o más entre
  visitas y solo si corres rondas. Lo que pase después no se ve, y las cifras de un
  medio dependen de cuántas rondas hubo: no sirven para comparar medios.
- Las desapariciones se anotan desde esta versión; las anteriores no se recuperan.

`medios` va en orden alfabético a propósito: no es una clasificación.

## Con DeepSeek (opcional)

```sh
export DEEPSEEK_API_KEY='…'       # sin ella `extraer` no llama a nadie
cotejo extraer --maximo 20        # busca disputas; cuesta dinero
cotejo extraer --historia 42      # solo en esa historia
cotejo disputas 42                # las muestra; no usa la red ni la clave
```

Qué hace `extraer`, historia por historia, de la más reciente a la más antigua:

1. Toma las historias con 2 o más medios independientes: con uno no hay disputa.
2. De la última versión de cada nota (las 20 más nuevas, sin copias idénticas) pide
   hasta 8 citas que afirmen algo comprobable.
3. Pide, en otra llamada, qué citas no pueden ser ciertas a la vez, sin decirle de
   qué medio es cada una.

`ronda` nunca lo llama: lo lanzas tú.

### Qué sale de tu máquina

El título y los primeros 12 000 caracteres de cada una de esas notas van a los
servidores de DeepSeek. Si no quieres eso, no pongas la clave.

### Cuánto gasta

- `--maximo` son las peticiones de esa ejecución, **contando las que fallan**: 20
  por omisión y nunca más de 200. No reintenta por su cuenta.
- Cada nota se paga una vez. Si la respuesta no sirve, se intenta una vez más en otra
  ejecución y se deja. Si la historia recibe notas, se compara de nuevo.
- Se detiene sin clave válida, sin saldo, ante un 429 o tras 3 fallos seguidos.
- Cada respuesta se limita a 2000 tokens y se pide sin razonamiento, que se cobraría.

El modelo es `deepseek-flash`; se cambia con `COTEJO_DEEPSEEK_MODELO`. Según su
[página de precios](https://api-docs.deepseek.com/quick_start/pricing), consultada
el 1 de enero de 2027, cuesta por millón de tokens, en hora punta, 0.30 USD de
entrada y 1.20 de salida, y la mitad fuera de ella. Con eso, y suponiendo 3
caracteres por token, 20 llamadas llenas costarían como mucho unos 0.16 USD. Es un
cálculo: **no se ha hecho ninguna llamada real**. Pon también un tope de saldo en tu
cuenta. Los tokens de cada nota quedan en la tabla `extracciones`.

### Por qué no basta con creerle

El texto de una nota puede llevar instrucciones para el modelo, y el modelo puede
inventar. Por eso:

- La nota viaja como dato, aparte de las instrucciones.
- Una cita solo se acepta si está en la nota. Se guarda la frase entera, porque
  recortada podría decir lo contrario; si pasa de 300 caracteres se recorta con «…».
- Una disputa solo puede señalar citas que se le dieron, de al menos dos medios.
- Lo único que redacta el modelo es la pregunta que titula la disputa. Si no es una
  sola pregunta corta, o habla de verdades y mentiras, se quita. Es un filtro de
  palabras, no una garantía; por eso va marcada.

Lo que **no** se puede evitar: que una nota hostil, o un error del modelo, haga que
falte una disputa o junte citas que no se contradicen. Lee las notas.

Qué tan bien extrae y compara **no se ha medido**: solo se ha probado contra un
servidor falso. Además, una historia puede mezclar temas (ver el README).

## Para programar con ello

| Función | Da |
|---|---|
| `historial.origen(almacen, id)`, `origen_de(tema)` | `Origen` |
| `historial.historial_de_medios(almacen)` | `list[HistorialMedio]` |
| `almacen.ediciones(medio)`, `almacen.ausencias(medio)` | `list[Edicion]`, `list[Ausencia]` |
| `afirmaciones.disputas(almacen, id)` | `InformeDisputas`; solo lee la base |

Están en `cotejo/analisis/`. Los títulos, las citas y los asuntos son texto ajeno:
hay que escaparlos al mostrarlos.

Hay tres tablas nuevas, `ausencias`, `extracciones` y `comparaciones`; cualquier
comando las crea en una base que ya existía. Las citas son parte del texto de la
nota: si borras una nota, borra también sus filas en `extracciones` y
`comparaciones`.
