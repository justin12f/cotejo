#!/usr/bin/env bash
# Una ronda tras otra, con pausa entre ellas. Es el servicio `rondas` de compose.
# Como la pausa empieza al terminar la ronda, nunca se enciman.
set -uo pipefail

intervalo=${COTEJO_INTERVALO:-21600}
if ! [[ $intervalo =~ ^[1-9][0-9]*$ ]]; then
    echo "COTEJO_INTERVALO debe ser un número entero de segundos mayor que 0." >&2
    exit 2
fi

hijo=
detener() {
    trap - TERM INT
    [[ -n $hijo ]] && kill "$hijo" 2>/dev/null
    wait
    exit 0
}
trap detener TERM INT

# En segundo plano y con `wait`: así una señal se atiende enseguida.
while :; do
    echo "$(date -u +%FT%TZ) Empieza la ronda."
    "$(dirname "$0")/ronda.sh" &
    hijo=$!
    codigo=0
    wait "$hijo" || codigo=$?
    echo "$(date -u +%FT%TZ) Ronda terminada con código $codigo. La siguiente, en $intervalo s."
    # La espera se aprovecha para lo antiguo, si se pide: nunca junto a una ronda.
    fin=$((SECONDS + intervalo))
    if [[ ${COTEJO_HISTORICO:-0} == 1 ]]; then
        "$(dirname "$0")/historico.sh" "$intervalo" &
        hijo=$!
        wait "$hijo" || echo "$(date -u +%FT%TZ) Archivo terminado con código $?."
    fi
    if ((fin > SECONDS)); then
        sleep $((fin - SECONDS)) &
        hijo=$!
        wait "$hijo"
    fi
done
