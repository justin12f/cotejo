// Pinta una página con Chrome para `cotejo/navegador.py`. Ver docs/navegador.md.
//
// Habla por líneas de JSON: recibe el trabajo, pregunta `{"permiso": url}` por
// cada cosa que la página quiere pedir y termina con `{"estado", "html"}` o
// `{"error", "estado"?}`. No disfraza el navegador ni sortea bloqueos.

import { lookup } from 'node:dns/promises';
import { realpathSync } from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

// En IPv4 se excluye lo reservado; en IPv6 solo se admite lo global, y así
// quedan fuera ::1, fe80::, fd00::, las IPv4 envueltas y NAT64.
const reservadas = new net.BlockList();
for (const [red, bits] of [
  ['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8],
  ['169.254.0.0', 16], ['172.16.0.0', 12], ['192.0.0.0', 24], ['192.0.2.0', 24],
  ['192.88.99.0', 24], ['192.168.0.0', 16], ['198.18.0.0', 15],
  ['198.51.100.0', 24], ['203.0.113.0', 24], ['224.0.0.0', 3],
]) reservadas.addSubnet(red, bits, 'ipv4');
const globales = new net.BlockList();
globales.addSubnet('2000::', 3, 'ipv6');
const tuneles = new net.BlockList(); // Teredo, documentación y 6to4
tuneles.addSubnet('2001::', 23, 'ipv6');
tuneles.addSubnet('2001:db8::', 32, 'ipv6');
tuneles.addSubnet('2002::', 16, 'ipv6');

export function esPublica(ip) {
  switch (net.isIP(ip)) {
    case 4: return !reservadas.check(ip, 'ipv4');
    case 6: return globales.check(ip, 'ipv6') && !tuneles.check(ip, 'ipv6');
    default: return false;
  }
}

const puertoDe = (url) => url.port || (/^(https|wss):$/.test(url.protocol) ? '443' : '80');
const destinoDe = (url) => `${url.hostname}:${puertoDe(url)}`;

// IP a la que se puede conectar para llegar a `url`, o null. `permitidas`
// (servidor:puerto) solo lo usan las pruebas, para su servidor local.
async function direccion(url, permitidas) {
  const servidor = url.hostname.replace(/^\[|\]$/g, '');
  let ips;
  try {
    ips = net.isIP(servidor)
      ? [servidor]
      : (await lookup(servidor, { all: true })).map((cada) => cada.address);
  } catch {
    return null;
  }
  if (!permitidas.includes(destinoDe(url)) && !ips.every(esPublica)) return null;
  return ips[0] ?? null;
}

// Todo lo que sale de Chrome pasa por aquí. Solo se llega a los destinos ya
// aprobados, y a la IP que se acaba de comprobar: un DNS que cambia no cuela.
export function crearProxy({ aprobados, permitidas, maxBytes, alPasarse }) {
  let bytes = 0;
  const contar = (trozo) => {
    bytes += trozo.length;
    if (bytes > maxBytes) alPasarse();
  };
  const abrir = async (url) =>
    aprobados.has(destinoDe(url)) ? direccion(url, permitidas) : null;

  const proxy = http.createServer(async (pedido, respuesta) => {
    let url;
    try { url = new URL(pedido.url); } catch { url = null; }
    const ip = url?.protocol === 'http:' ? await abrir(url) : null;
    if (!ip) return respuesta.writeHead(403).end();
    const cabeceras = { ...pedido.headers, connection: 'close' };
    delete cabeceras['proxy-connection'];
    const salida = http.request(
      {
        host: ip,
        port: puertoDe(url),
        method: pedido.method,
        path: url.pathname + url.search,
        headers: cabeceras,
      },
      (entrada) => {
        respuesta.writeHead(entrada.statusCode, entrada.headers);
        entrada.on('data', contar);
        entrada.pipe(respuesta);
      },
    );
    salida.on('error', () => respuesta.destroy());
    pedido.pipe(salida);
  });

  proxy.on('connect', async (pedido, cliente, cabeza) => {
    cliente.on('error', () => {});
    let url;
    try { url = new URL(`https://${pedido.url}`); } catch { url = null; }
    const ip = url ? await abrir(url) : null;
    if (!ip) return cliente.end('HTTP/1.1 403 Forbidden\r\n\r\n');
    const sitio = net.connect(Number(puertoDe(url)), ip, () => {
      cliente.write('HTTP/1.1 200 Connection Established\r\n\r\n');
      sitio.write(cabeza);
      sitio.on('data', contar);
      sitio.pipe(cliente);
      cliente.pipe(sitio);
    });
    sitio.on('error', () => cliente.destroy());
    cliente.on('close', () => sitio.destroy());
  });
  return proxy;
}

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

  const aprobados = new Set();
  const delSitio = new Set();
  const proxy = crearProxy({
    aprobados,
    permitidas: trabajo.permitidas,
    maxBytes: trabajo.maxBytes,
    alPasarse: () => {
      fallar(`la página pasa del máximo de ${trabajo.maxBytes} bytes`);
      proxy.closeAllConnections();
    },
  });
  await new Promise((listo) => proxy.listen(0, '127.0.0.1', listo));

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
        `--proxy-server=http://127.0.0.1:${proxy.address().port}`,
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
      // Antes de preguntar: Python no debe pedir robots.txt a la red interna.
      if (!(await direccion(url, trabajo.permitidas))) {
        if (principal) fallar(`${url.hostname}: dirección privada o desconocida`);
        return false;
      }
      const { permitida, mismoSitio } = await preguntar(url.href);
      if (!permitida) return false;
      if (mismoSitio) delSitio.add(url.origin);
      aprobados.add(destinoDe(url));
      return true;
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
      } else if (respuesta.status() === 429 && delSitio.has(new URL(respuesta.url()).origin)) {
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

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  await principal();
}
