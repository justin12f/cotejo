#!/usr/bin/env bash
# Captura del archivo antiguo durante $1 segundos, con el mismo candado que las
# rondas: ni se enciman ni corre mientras se restaura una copia.
#
#   COTEJO_FUENTES     lista de medios (fuentes.toml)
#   COTEJO_ESTADO      por dónde va (junto al candado)
#   COTEJO_MIN_LIBRE   GB de disco que no se tocan (20)
#   COTEJO_CANDADO     archivo del candado
set -euo pipefail

segundos=${1:?uso: historico.sh SEGUNDOS}
candado=${COTEJO_CANDADO:-${XDG_STATE_HOME:-$HOME/.local/state}/cotejo/ronda.lock}
mkdir -p "$(dirname "$candado")"

exec 9>>"$candado"
if ! flock --nonblock 9; then
    echo "Ya hay una ronda o una restauración en curso; no se empieza." >&2
    exit 75
fi

# El plazo de `--segundos` se mira entre notas; `timeout` cubre un atasco.
exec timeout --kill-after=60 "$((segundos + 600))" \
    cotejo historico --fuentes "${COTEJO_FUENTES:-fuentes.toml}" \
    --estado "${COTEJO_ESTADO:-$(dirname "$candado")/historico.json}" \
    --segundos "$segundos" --min-libre "${COTEJO_MIN_LIBRE:-20}"
