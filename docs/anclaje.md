# Anclar fuera la prueba de existencia

**Estado: preparado y apagado.** No se ha publicado ningún hash en ningún sitio.
Solo se ha probado contra un calendario de mentira en la misma máquina. Falta que
Justin decida (ver [La decisión](#la-decisión)).

Consultado en documentación oficial el 1 de enero de 2027.

## Para qué sirve

La cadena de lotes vive en la base de Cotejo, y quien controle la base puede
rehacerla. Anclar deja fuera, donde Cotejo no puede cambiarla, una huella del lote.
Así un tercero puede comprobar que **esos datos ya existían antes de cierta fecha**.

Anclar **no** prueba que el medio publicara la nota, que lo que dice sea cierto, que
`visto_en` sea exacto ni que el archivo esté completo.

## Opciones

| | [OpenTimestamps][ots] | Sello RFC 3161 ([FreeTSA][freetsa], [Sigstore TSA][sig-tsa], [DigiCert][digicert]) | [Sigstore Rekor][rekor] | Publicar el hash a mano |
|---|---|---|---|---|
| Costo | Gratis, sin cuenta ni llave. Los calendarios viven de donaciones | FreeTSA: gratis, 1 petición por segundo. Las páginas consultadas de Sigstore y DigiCert no mencionan precio | La documentación consultada no menciona precio | Gratis |
| Qué prueba | Existía antes de un bloque de Bitcoin | Existía a la hora que firma la autoridad | Una sola parte atestigua que existía antes de una hora | Existía cuando lo fechó la plataforma |
| Precisión | Horas; un día en el peor caso, [según su autor][anuncio] | FreeTSA declara ±500 ms, sin garantizarlo para cada sello | La versión 2 [ya no da la hora][rekor2]: hay que pedirla a una autoridad RFC 3161 | La que muestre la plataforma |
| En quién se confía | En que nadie rehace la cadena de Bitcoin. El calendario puede negar el servicio, [no dar pruebas falsas][anuncio] | En la autoridad. [Si roban su llave][rfc3161], sus sellos dejan de ser fiables | En quien opera el registro y en que alguien lo vigile | En la plataforma y en que no borre la cuenta |
| Cuánto dura | Mientras se conserven el recibo y las cabeceras de Bitcoin | Depende del certificado. El anterior de FreeTSA dejó de valer en marzo de 2026; el actual llega a febrero de 2040 | Mientras exista el registro; en la versión 2 rota de dirección | Mientras exista la plataforma |
| Inconvenientes | No prueba nada hasta que entra en un bloque, normalmente unas horas después | FreeTSA no es una autoridad cualificada, no tiene auditoría externa ni garantiza nada | Pensado para firmas de software; habría que crear y cuidar una llave | No se automatiza |

Una transacción propia en Bitcoin u otra cadena se descartó: exige cartera, llaves y
dinero, y OpenTimestamps junta los hashes de mucha gente en una sola transacción.

No se investigó qué valor legal tiene cada opción en México. Si hace falta para un
juicio, hay que preguntárselo a un abogado.

**Recomendación: OpenTimestamps.** Es la única de las cuatro en la que la fecha no
depende de creerle a una empresa o a una persona. El recibo es un archivo de formato
abierto que se comprueba con el [cliente oficial][cliente], sin Cotejo. Su biblioteca
de Python sigue mantenida (0.5.0, octubre de 2026; LGPL-3.0 o posterior, se usa como
dependencia sin copiarla).

## Qué saldría de la máquina

- **Un hash de 32 bytes por envío**, aunque haya muchos lotes sin anclar. No es el de
  ningún lote: cada uno se mezcla antes con un número al azar, como hace el cliente
  oficial. De él no se saca ni el hash de un lote ni una nota.
- El calendario ve además tu IP, la hora y que el programa es `cotejo/0.1`.
- **No se puede deshacer.** El calendario lo conserva y el compromiso queda en Bitcoin
  para siempre. No hay forma de pedir que lo borren.
- Si enseñas un recibo junto con su lote, quien lo reciba sabrá que ese hash era tuyo.
  El lote dice cuántas notas tiene y cuándo se selló, no cuáles son.

## Cómo se usa

Nada se ancla solo: ni `ronda` ni `sellar` lo hacen, y no hay calendario por omisión.

```sh
pip install '.[anclaje]'

cotejo anclar        # no publica: explica qué saldría y cuántos lotes faltan
```

**Este comando sí publica. No lo ejecutes sin haber decidido anclar:**

```sh
cotejo anclar --confirmo-publicar \
  --calendario https://a.pool.opentimestamps.org \
  --calendario https://b.pool.opentimestamps.org \
  --calendario https://a.pool.eternitywall.com \
  --calendario https://ots.btc.catallaxy.com
```

Son los cuatro que usa por omisión el cliente oficial. Basta con que responda uno; con
varios, si uno desaparece antes de completar el recibo queda otro. El recibo de cada
lote se guarda en la tabla `anclajes` de la base. **Haz copia de ella:** un recibo
perdido no se puede volver a pedir.

Un día después:

```sh
cotejo anclajes --completar         # pide el camino hasta el bloque; no publica nada
cotejo anclajes                     # comprueba los recibos, sin red
cotejo anclajes --exportar carpeta  # lote-N.json y lote-N.json.ots
```

`--completar` solo pregunta a los calendarios públicos conocidos, o a los que le des
con `--calendario`.

### Qué dice `cotejo anclajes`

- **Pendiente:** un calendario prometió incluirlo. Ante terceros todavía no vale.
- **Sin contrastar:** el recibo lleva a la raíz de Merkle de un bloque concreto. Falta
  ver que ese bloque de Bitcoin tiene esa raíz.
- **Ya existía el…:** la cabecera que diste tiene esa raíz y mucho trabajo detrás.
  Falta una cosa que Cotejo no puede ver sin red: que sea de verdad la del bloque de
  esa altura. Compara el hash que muestra en dos exploradores distintos.
- **Ya no está en la cadena:** hay recibo de un lote que la base ya no tiene. Alguien
  rehízo o borró lotes, o esa no es la base. Sale con código 1.

La cabecera (160 cifras hexadecimales) se pide a un nodo propio, con
`bitcoin-cli getblockhash ALTURA` y `bitcoin-cli getblockheader HASH false`, o a un
explorador con la [API de Esplora][esplora] (`/block-height/ALTURA` y
`/block/HASH/header`). Con un nodo propio no hay que creerle a nadie.

```sh
cotejo anclajes --cabecera 0000…
```

### Cómo lo comprueba un tercero, sin Cotejo

1. Comprueba la prueba de la nota (`cotejo comprobar p.json`). Da el hash de su lote.
2. Mira que el SHA-256 de `lote-N.json` sea ese hash: `sha256sum lote-N.json`.
3. Ejecuta `ots verify lote-N.json.ots` con el cliente oficial. Necesita un nodo de
   Bitcoin; sin él, `ots --no-bitcoin verify` dice qué bloque y qué raíz mirar a mano.

Por eso se ancla **cada** lote y no solo el último: la prueba de una nota lleva su
lote, no los que vienen después.

## Límites

- La fecha probada es la del bloque, no la de captura. Lo capturado hoy y anclado
  dentro de un mes solo prueba que existía dentro de un mes. Conviene anclar seguido.
- Hacia atrás no arregla nada: si alguien cambió una nota antes de anclar, lo que queda
  anclado es lo cambiado.
- Mientras el recibo está pendiente depende de que el calendario siga vivo.
- Si todos los calendarios fallan se avisa, pero alguno pudo recibir el hash. Repetir
  publica otro distinto; no hace daño.
- `anclajes` no mira las notas; eso lo hace `cotejo verificar`.
- No se ha probado con un calendario real ni con un bloque real posterior al 0.

## La decisión

Justin, hay que elegir una:

1. **Anclar con OpenTimestamps (recomendada).** Es gratis. A cambio, un hash que no
   revela nada queda publicado para siempre.
2. **Seguir a mano:** publicar tú el hash que muestra `cotejo sellar`.
3. **No anclar.** Las fechas de Cotejo no cuentan ante terceros.

Si eliges la 1, faltan dos respuestas:

- **¿Cada cuánto?** Recomendado: una vez al día si hay rondas diarias. Cada envío
  cubre todos los lotes pendientes.
- **¿A mano o automático?** Recomendado: las primeras veces a mano. Automatizarlo
  significa dejar escrita la confirmación en una tarea programada, y eso es publicar
  sin que nadie mire.

[ots]: https://opentimestamps.org/
[cliente]: https://github.com/opentimestamps/opentimestamps-client
[anuncio]: https://petertodd.org/2016/opentimestamps-announcement
[freetsa]: https://www.freetsa.org/freetsa.html
[sig-tsa]: https://docs.sigstore.dev/cosign/verifying/timestamps/
[digicert]: https://knowledge.digicert.com/general-information/rfc3161-compliant-time-stamp-authority-server
[rekor]: https://docs.sigstore.dev/about/security/
[rekor2]: https://blog.sigstore.dev/rekor-v2-ga/
[rfc3161]: https://www.rfc-editor.org/rfc/rfc3161
[esplora]: https://github.com/Blockstream/esplora/blob/master/API.md
