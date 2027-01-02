"""Un medio inventado: robots.txt, RSS y tres notas. Solo para prueba-local.sh."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NOTAS = {
    "/nota/1": ("Inventan un puente de prueba", "El puente de mentira cruza un río que no existe."),
    "/nota/2": ("La feria ficticia abre sus puertas", "La feria ficticia ofrece juegos que nadie ha visto."),
    "/nota/3": ("Un tren imaginario llega a tiempo", "El tren imaginario salió de una estación de papel."),
}


class Medio(BaseHTTPRequestHandler):
    def do_GET(self):
        estado, tipo = 200, "text/html; charset=utf-8"
        if self.path == "/robots.txt":
            tipo, cuerpo = "text/plain", "User-agent: *\nDisallow: /privado\n"
        elif self.path == "/feed":
            tipo = "application/rss+xml"
            notas = "".join(
                f"<item><title>{titulo}</title><link>http://medio:8080{ruta}</link></item>"
                for ruta, (titulo, _) in NOTAS.items()
            )
            cuerpo = (
                '<rss version="2.0"><channel><title>Medio de prueba</title>'
                f"<link>http://medio:8080/</link><description>.</description>{notas}"
                "</channel></rss>"
            )
        elif self.path in NOTAS:
            titulo, frase = NOTAS[self.path]
            parrafos = "".join(f"<p>{frase} Párrafo {n} de la nota.</p>" for n in range(1, 9))
            cuerpo = (
                f'<html lang="es"><head><title>{titulo}</title></head><body><article>'
                f"<h1>{titulo}</h1>{parrafos}</article></body></html>"
            )
        else:
            estado, cuerpo = 404, "no existe"
        datos = cuerpo.encode()
        self.send_response(estado)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)


ThreadingHTTPServer(("0.0.0.0", 8080), Medio).serve_forever()
