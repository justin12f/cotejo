#!/usr/bin/env bash
# Prueba de punta a punta de la imagen y compose.yaml, sin tocar ningún medio:
# una ronda contra un sitio inventado, el candado, la web, copia y restauración.
# Usa su propio proyecto de compose y al terminar borra todo lo que creó.
#
#   COTEJO_SIN_WEB=1   no probar la web (para una copia que aún no la tenga)
set -euo pipefail
cd "$(dirname "$0")/.."

export COMPOSE_PROJECT_NAME=cotejo-infra-prueba
export COMPOSE_FILE=compose.yaml:despliegue/prueba/compose.prueba.yaml
export COMPOSE_ENV_FILES=/dev/null  # que no lea tu .env
export COTEJO_IMAGEN=cotejo-infra-prueba:local
export COTEJO_PUERTO=${COTEJO_PUERTO:-18765}
export COTEJO_INTERVALO=86400 COTEJO_LIMITE=20 COTEJO_MAX_SEGUNDOS=600
POSTGRES_PASSWORD=$(openssl rand -hex 24)
COTEJO_PG_CLAVE=$(openssl rand -hex 24)
export POSTGRES_PASSWORD COTEJO_PG_CLAVE

COTEJO_COPIAS=$(mktemp -d)
export COTEJO_COPIAS
limpiar() {
    local codigo=$?
    if ((codigo)); then docker compose logs --tail 60 || true; fi
    docker compose down --volumes --remove-orphans --timeout 5
    docker image rm "$COTEJO_IMAGEN" > /dev/null || true
    rm -rf -- "$COTEJO_COPIAS"
    exit "$codigo"
}
trap limpiar EXIT

paso() { printf '\n== %s\n' "$*"; }
fallar() { echo "FALLO: $*" >&2; exit 1; }
consulta() { docker compose exec -T postgres psql --no-psqlrc -qAt -U postgres -d cotejo -c "$1"; }
esperar() {  # esperar SEGUNDOS MENSAJE ORDEN...
    local fin=$((SECONDS + $1)) mensaje=$2
    shift 2
    until "$@"; do
        ((SECONDS < fin)) || fallar "$mensaje"
        sleep 1
    done
}
ronda_terminada() { docker compose logs --no-log-prefix rondas | grep 'Ronda terminada' > /dev/null; }

paso "Construir y arrancar"
docker compose build
docker compose up -d --wait postgres
docker compose up -d rondas

paso "Sin root, sin escritura y sin salida a internet"
[[ $(docker compose exec -T rondas id -u) == 10001 ]] || fallar "corre como root"
if docker compose exec -T rondas touch /app/x 2> /dev/null; then fallar "el sistema de archivos se puede escribir"; fi
if docker compose exec -T rondas python -c 'import socket; socket.create_connection(("1.1.1.1", 443), 3)' 2> /dev/null; then
    fallar "la prueba tiene salida a internet"
fi
[[ $(consulta "SELECT rolsuper FROM pg_roles WHERE rolname = 'cotejo'") == f ]] || fallar "cotejo es superusuario"

paso "La imagen tal cual no llega a la red interna"
docker compose exec -T -e OBSCURA_ALLOW_PRIVATE_NETWORK=1 rondas python -c '
from cotejo.cortesia import abrir
from cotejo.red import DireccionNoPermitida
try:
    abrir("http://medio:8080/feed")
except Exception as error:
    while error and not isinstance(error, DireccionNoPermitida):
        error = getattr(error, "reason", None) or error.__cause__
    raise SystemExit(0 if error else 1)
raise SystemExit(1)' || fallar "la imagen llegó a una dirección privada"

paso "Una ronda de verdad contra el medio inventado"
esperar 180 "la ronda no terminó" ronda_terminada
docker compose logs --no-log-prefix rondas
docker compose logs --no-log-prefix rondas | grep 'terminada con código 0' > /dev/null || fallar "la ronda falló"
[[ $(consulta 'SELECT count(*) FROM notas') == 3 ]] || fallar "no hay 3 notas"
docker compose exec -T rondas cotejo verificar | grep 'Selladas: 3' > /dev/null || fallar "no selló las 3"

paso "No se enciman dos rondas"
# shellcheck disable=SC2016  # lo expande el sh del contenedor
docker compose exec -T rondas sh -c '
    flock "$COTEJO_CANDADO" sleep 10 &
    sleep 1
    ronda.sh; test $? -eq 75' || fallar "el candado no detuvo la segunda ronda"

if [[ -z ${COTEJO_SIN_WEB:-} ]]; then
    paso "La web, solo en 127.0.0.1"
    docker compose up -d --wait web
    [[ $(docker compose port web 8000) == "127.0.0.1:$COTEJO_PUERTO" ]] || fallar "puerto expuesto"
    curl --fail --silent --show-error --output /dev/null "http://127.0.0.1:$COTEJO_PUERTO/salud"
else
    paso "SIN COMPROBAR: la web (COTEJO_SIN_WEB)"
fi

paso "Copia"
huella="SELECT md5(string_agg(md5(notas::text), '' ORDER BY id)) FROM notas"
original=$(consulta "$huella")
despliegue/copia.sh compose
copia=$(echo "$COTEJO_COPIAS"/cotejo-*.dump)

paso "Con rondas en marcha no se restaura"
codigo=0
despliegue/restaurar.sh compose "$copia" || codigo=$?
((codigo == 75)) || fallar "restauró con las rondas en marcha"

paso "Una copia dañada no se restaura"
docker compose stop rondas
mkdir "$COTEJO_COPIAS/mala"
cp "$copia" "$copia.sha256" "$COTEJO_COPIAS/mala/"
printf 'x' >> "$COTEJO_COPIAS/mala/$(basename "$copia")"
if despliegue/restaurar.sh compose "$COTEJO_COPIAS/mala/$(basename "$copia")"; then fallar "restauró una copia dañada"; fi

paso "Una restauración que falla a medias deja la base como estaba"
head -c "$(($(stat -c %s "$copia") / 2))" "$copia" > "$COTEJO_COPIAS/mala/corta.dump"
if despliegue/restaurar.sh compose "$COTEJO_COPIAS/mala/corta.dump"; then fallar "restauró media copia"; fi
[[ $(consulta "$huella") == "$original" ]] || fallar "la base cambió"
[[ $(consulta "SELECT count(*) FROM pg_database WHERE datname LIKE 'cotejo_%'") == 0 ]] || fallar "quedó una base a medias"

paso "Perder notas y restaurar"
consulta "DELETE FROM temas; DELETE FROM enlaces; DELETE FROM notas WHERE id = 1; UPDATE notas SET titulo = 'alterado' WHERE id = 2"
despliegue/restaurar.sh compose "$copia"
[[ $(consulta "$huella") == "$original" ]] || fallar "lo restaurado no es igual a lo copiado"
docker compose run --rm -T --no-deps rondas cotejo verificar | grep 'Sin cambios a la vista' > /dev/null || fallar "verificar"

paso "Restaurar en un servidor nuevo"
docker compose down --volumes --timeout 5
docker compose up -d --wait postgres
despliegue/restaurar.sh compose "$copia"
[[ $(consulta "$huella") == "$original" ]] || fallar "en limpio no es igual a lo copiado"
# El usuario normal debe poder seguir escribiendo.
docker compose run --rm -T --no-deps rondas cotejo sellar > /dev/null || fallar "cotejo no puede escribir"

paso "Todo bien"
