#!/usr/bin/env bash
# Una ronda, si no hay otra en curso. Lo usan el contenedor y systemd.
# Sale con 75 si otra ronda (o una restauración) tiene el candado.
#
#   COTEJO_FUENTES        lista de medios (fuentes.toml)
#   COTEJO_LIMITE         notas nuevas por medio (20)
#   COTEJO_MAX_SEGUNDOS   corta una ronda atascada (10800)
#   COTEJO_CANDADO        archivo del candado
set -euo pipefail

candado=${COTEJO_CANDADO:-${XDG_STATE_HOME:-$HOME/.local/state}/cotejo/ronda.lock}
mkdir -p "$(dirname "$candado")"

# El candado vive lo que viva el proceso: no queda puesto tras un corte.
exec 9>>"$candado"
if ! flock --nonblock 9; then
    echo "Ya hay una ronda o una restauración en curso; no se empieza otra." >&2
    exit 75
fi

exec timeout --kill-after=60 "${COTEJO_MAX_SEGUNDOS:-10800}" \
    cotejo ronda --fuentes "${COTEJO_FUENTES:-fuentes.toml}" --limite "${COTEJO_LIMITE:-20}"
