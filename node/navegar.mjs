// Pinta una página con Chrome para `cotejo/navegador.py`. Ver docs/navegador.md.
//
// Habla por líneas de JSON: recibe el trabajo, pregunta `{"permiso": url}` por
// cada cosa que la página quiere pedir y termina con `{"estado", "html"}` o
// `{"error", "estado"?}`. Chrome sale por el proxy de `cotejo/salida.py`, que es
// quien decide a qué direcciones se llega. No disfraza el navegador ni sortea bloqueos.

import { createInterface } from 'node:readline';

async function principal() {
  const lineas = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
  const leer = async () => JSON.parse((await lineas.next()).value);
  const decir = (mensaje) =>
    new Promise((listo) => process.stdout.write(`${JSON.stringify(mensaje)}\n`, listo));

  const trabajo = await leer();
  const objetivo = new URL(trabajo.url);
  objetivo.hash = '';

  let turno = Promise.resolve(); // una pregunta cada vez
  const preguntar = (url) => {
    const respuesta = turno.then(async () => {
      await decir({ permiso: url });
      return leer();
    });
    turno = respuesta.catch(() => {});
    return respuesta;
  };

  let fallo = null;
  let abortar;
  const fallado = new Promise((_, rechazar) => { abortar = rechazar; });
  fallado.catch(() => {});
  const fallar = (error, estado) => {
    if (fallo) return;
    fallo = { error, estado };
    abortar(new Error(error));
  };

  let navegador;
  let estado = null;
  let peticiones = 0;
  let navegado = false;
  const reloj = setTimeout(() => fallar('la página tardó demasiado'), trabajo.plazoMs);
  const pintar = async () => {
    const { default: puppeteer } = await import('puppeteer-core');
    navegador = await puppeteer.launch({
      executablePath: trabajo.chrome,
      headless: true,
      pipe: true, // sin puerto de depuración al que una página pueda llegar
      ignoreDefaultArgs: ['--disable-popup-blocking'],
      args: [
        `--user-agent=${trabajo.agente}`,
        `--proxy-server=${trabajo.proxy}`,
        '--proxy-bypass-list=<-loopback>', // también lo local pasa por el proxy
        '--disable-quic',
        '--dns-prefetch-disable',
        '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
      ],
    });
    const pagina = await navegador.newPage();
    await pagina.setRequestInterception(true);
    await pagina.setBypassServiceWorker(true);
    // Lo que pidieran por estas vías no pasaría por robots.txt.
    await pagina.evaluateOnNewDocument(() => {
      delete window.Worker;
      delete window.SharedWorker;
      delete window.WebSocket;
    });
    pagina.on('error', () => fallar('la página se cayó')); // sin memoria, por ejemplo
    pagina.on('dialog', (dialogo) => dialogo.dismiss().catch(() => {}));

    const decidir = async (peticion) => {
      const url = new URL(peticion.url());
      url.hash = '';
      const principal =
        peticion.isNavigationRequest() && peticion.frame() === pagina.mainFrame();
      if (fallo || (estado !== null && (estado < 200 || estado > 299))) return false;
      if (principal) {
        // Solo la dirección ya comprobada y una vez: ni redirecciones ni recargas.
        if (url.href !== objetivo.href) {
          fallar(`redirige a otra página: ${url.href}`);
          return false;
        }
        if (navegado) return false;
        navegado = true;
      } else if (
        peticion.method() !== 'GET'
        || !['script', 'xhr', 'fetch'].includes(peticion.resourceType())
      ) {
        return false; // ni imágenes, marcos, estilos o envíos
      }
      peticiones += 1;
      if (peticiones > trabajo.maxPeticiones) {
        fallar(`la página hace más de ${trabajo.maxPeticiones} peticiones`);
        return false;
      }
      if (!['http:', 'https:'].includes(url.protocol)) return false;
      return (await preguntar(url.href)).permitida;
    };

    pagina.on('request', async (peticion) => {
      try {
        if (await decidir(peticion)) await peticion.continue();
        // `aborted` deja la página como está, sin pintar un error encima.
        else await peticion.abort('aborted');
      } catch {
        // la página ya se cerró
      }
    });
    pagina.on('response', (respuesta) => {
      const peticion = respuesta.request();
      if (peticion.isNavigationRequest() && peticion.frame() === pagina.mainFrame()) {
        // Una redirección no es la respuesta: a dónde va se decide al pedirlo.
        if (respuesta.status() < 300 || respuesta.status() > 399) {
          estado ??= respuesta.status();
        }
      } else if (respuesta.status() === 429) {
        fallar('el sitio respondió 429 a una petición de la página', 429);
      }
    });

    try {
      await pagina.goto(objetivo.href, { waitUntil: 'load', timeout: trabajo.plazoMs / 2 });
    } catch (error) {
      if (estado === null) throw error; // si respondió, se toma lo que haya
    }
    if (estado < 200 || estado > 299) return { estado, html: '' };

    // Hasta que el HTML lleve segundo y medio sin cambiar, o 5 segundos.
    let html = await pagina.content();
    for (let iguales = 0, vueltas = 0; iguales < 6 && vueltas < 20; vueltas += 1) {
      await new Promise((listo) => setTimeout(listo, 250));
      const ahora = await pagina.content();
      iguales = ahora === html ? iguales + 1 : 0;
      html = ahora;
    }
    if (Buffer.byteLength(html) > trabajo.maxHtml) {
      fallar(`la página es demasiado grande (más de ${trabajo.maxHtml} bytes)`);
    }
    return { estado, html };
  };

  let resultado;
  try {
    resultado = await Promise.race([pintar(), fallado]);
  } catch (error) {
    resultado = { error: String(error.message ?? error) };
  }
  clearTimeout(reloj);
  await decir(fallo ?? resultado);
  await navegador?.close().catch(() => {});
  process.exit(0);
}

await principal();
