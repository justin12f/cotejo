# Medios

Qué medios están en [`fuentes.toml`](../fuentes.toml) y cuáles se probaron y
quedaron fuera. Las fechas dicen cuándo se comprobó; un medio puede cambiar
después.

## Cómo se comprueba

- El RSS se lee con `cotejo.descubrir`: se identifica como `cotejo/0.1`, respeta
  `robots.txt` y pausa entre peticiones. Debe traer notas recientes.
- Para los medios nuevos, además, `cotejo ronda --limite 1` con una base temporal
  debe guardar una nota con texto.
- Un 403 o un 429 se respeta: no se prueba otra dirección para rodearlo, ni otra
  identificación, ni un intermediario.

## En la lista

### Añadidos el 2027-01-01

La columna «Temas afines» cuenta las entradas del RSS cuyo título o resumen
menciona palabras como corrupción, desvío, fraude, contrato, auditoría o
fiscal. Es un conteo de un solo día y aproximado: no separa el tema de una
mención de paso. «Etiqueta» es el RSS de `tag/corrupcion` del propio sitio.

| Medio | Estado | Temas afines | Nota guardada (caracteres) |
|---|---|---|---|
| Raíchali | Chihuahua | 2 de 8 | 3913 |
| La Verdad Juárez | Chihuahua | 1 de 10; etiqueta: 4 de 10, hasta 2026-12-21 | 10064 |
| Vanguardia | Coahuila | 5 de 86 | 8060 |
| La Orquesta | San Luis Potosí | 0 de 10; etiqueta: 10 de 10, hasta 2025-02-18 | 871 |
| LJA.MX | Aguascalientes | 1 de 18 | 1121 |
| El Sur de Acapulco | Guerrero | 0 de 10; etiqueta: 9 de 10, hasta 2026-12-12 | 2968 |
| Página 3 | Oaxaca | 6 de 20 | 2265 |

Vanguardia fechaba alguna entrada de su RSS después del día de la consulta.

### Anteriores

MCCI, Quinto Elemento Lab, Pie de Página, Contralínea, Aristegui Noticias,
Excélsior, El Financiero, El Economista, Expansión Política, López-Dóriga,
Infobae México, Zeta Tijuana, ZonaDocs y Lado B dieron notas en la prueba del
2027-01-01 (ver el [README](../README.md#medios-en-la-prueba)); no se volvieron a
pedir en esta revisión. Pie de Página respondió 429 en esa prueba.

## Fuera de la lista

Comprobado el 2027-01-01.

### Bloquean o prohíben

| Medio | Motivo |
|---|---|
| La Jornada | El RSS responde, pero las notas dan 403 (prueba anterior del mismo día). Se quita de la lista |
| El Siglo de Torreón | El RSS (`/index.xml`) responde, pero tres notas seguidas dieron 403 |
| El Universal | `robots.txt` prohíbe todo el sitio (`Disallow: /`) a los agentes que no nombra |
| SinEmbargo | 403 al pedir `robots.txt` |
| Reporte Índigo | `robots.txt` no permite pedir `/feed/` |
| La Silla Rota | 403 al RSS (`/rss/`) |
| Noticaribe | `robots.txt` no permite pedir `/feed/` |
| Istmo Press | No dio acceso a `robots.txt`, así que no se pidió nada más |

### Sin un RSS que funcione

| Medio | Motivo |
|---|---|
| Animal Político | 530 al pedir `robots.txt` |
| Milenio | 404 en `/rss`; la portada no anuncia ningún RSS |
| Noroeste | 404 en `/rss`; la portada no anuncia ningún RSS |
| Proceso | 404 en `/rss/feed.html`; la portada no anuncia ningún RSS |
| PopLab | 404 en `/feed`; la portada no anuncia ningún RSS |
| e-consulta | 404 en `/rss.xml`; la portada no anuncia ningún RSS |
| AM, NTR Guadalajara, Al Calor Político, Eje Central | 404 en la dirección probada; no se buscó otra |
| Emeequis, Tribuna de Querétaro, Criterio Hidalgo | El RSS probado no se puede leer (XML mal formado) |
| Norte de Ciudad Juárez | El RSS trae entradas ajenas al medio; la última, de 2025-02-26 |

### RSS sin notas recientes

| Medio | Última entrada |
|---|---|
| Amapola Periodismo | 2026-11-06 |
| Desinformémonos | 2026-10-17 |

### RSS que funciona, cobertura sin comprobar

Traen notas recientes, pero en esta revisión no se vio cobertura reciente de
corrupción. No se probó a bajar sus notas. Son candidatos para revisar a mano.

| Medio | Estado | RSS |
|---|---|---|
| Chiapas Paralelo | Chiapas | `https://www.chiapasparalelo.com/feed` |
| Elefante Blanco | Tamaulipas | `https://elefanteblanco.mx/feed/` |
| Revista Espejo | Sinaloa | `https://revistaespejo.com/feed/` |
| Proyecto Puente | Sonora | `https://proyectopuente.com.mx/feed/` |
| Plumas Libres | Veracruz | `https://plumaslibres.com.mx/feed/` |
| Norte Digital | Chihuahua | `https://nortedigital.mx/feed/` |
| Diario de Yucatán | Yucatán | `https://www.yucatan.com.mx/feed` |
| Relatos Nayarit | Nayarit | `https://relatosnayarit.com/feed/` |
