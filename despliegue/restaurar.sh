#!/usr/bin/env bash
# Restaura una copia de copia.sh. No borra la base actual: la deja con otro nombre.
#
#   despliegue/restaurar.sh sqlite  ARCHIVO.db.gz
#   despliegue/restaurar.sh compose ARCHIVO.dump     # con `rondas` detenido
#
# Restaura solo copias tuyas: la de Postgres se ejecuta como superusuario.
set -euo pipefail
umask 077

if [[ $# -ne 2 || ! -f $2 ]]; then
    echo "Uso: $0 sqlite|compose ARCHIVO" >&2
    exit 2
fi
modo=$1
archivo=$(realpath "$2")
raiz=$(dirname "$(dirname "$(realpath "$0")")")
fecha=$(date -u +%Y%m%dt%H%M%Sz)

if [[ -f $archivo.sha256 ]]; then
    (cd "$(dirname "$archivo")" && sha256sum --check --quiet "$(basename "$archivo").sha256")
else
    echo "Aviso: no está $archivo.sha256; no se comprueba que el archivo esté entero." >&2
fi

restaurar_sqlite() {
    local base=${COTEJO_DB:-cotejo.db} candado sufijo
    if [[ $base == postgres://* || $base == postgresql://* ]]; then
        echo "COTEJO_DB es Postgres: usa el modo compose." >&2
        exit 2
    fi
    candado=${COTEJO_CANDADO:-${XDG_STATE_HOME:-$HOME/.local/state}/cotejo/ronda.lock}
    mkdir -p "$(dirname "$candado")"
    exec 9>>"$candado"
    if ! flock --nonblock 9; then
        echo "Hay una ronda en curso. Espera a que termine o detenla." >&2
        exit 75
    fi

    nueva=$base.nueva-$fecha  # global: la usa el trap cuando la función ya acabó
    trap 'rm -f -- "$nueva"' EXIT
    gzip -dc "$archivo" > "$nueva"
    python3 -I - "$nueva" <<'PY'
import sqlite3
import sys

base = sqlite3.connect(sys.argv[1])
estado = base.execute("PRAGMA integrity_check").fetchone()[0]
if estado != "ok":
    sys.exit(f"La copia no está íntegra: {estado}")
print("Notas:", base.execute("SELECT count(*) FROM notas").fetchone()[0])
PY
    cotejo verificar --db "$nueva" || echo "Aviso: \`verificar\` no quedó conforme; lee lo de arriba." >&2

    # Con su diario, si lo hay: sin él, la base anterior podría quedar dañada.
    for sufijo in "" -journal -wal -shm; do
        if [[ -e $base$sufijo ]]; then
            mv -- "$base$sufijo" "$base.antes-$fecha$sufijo"
        fi
    done
    mv -- "$nueva" "$base"
    trap - EXIT
    echo "Restaurada: $base"
    [[ -e $base.antes-$fecha ]] && echo "La anterior quedó en $base.antes-$fecha"
    echo "Si la web está corriendo, reiníciala: aún lee la base anterior."
}

sql() {
    docker compose exec -T postgres psql --no-psqlrc -qAt -v ON_ERROR_STOP=1 -U postgres -d postgres "$@"
}

restaurar_compose() {
    local nueva=cotejo_nueva_$fecha antes=cotejo_antes_$fecha existe web
    cd "$raiz"
    # También cuenta las de `docker compose run rondas`.
    proyecto=$(docker compose config --format json | python3 -Ic 'import json, sys; print(json.load(sys.stdin)["name"])')
    if [[ -n $(docker ps -q --filter "label=com.docker.compose.project=$proyecto" \
        --filter "label=com.docker.compose.service=rondas") ]]; then
        echo "El servicio rondas está corriendo. Detenlo: docker compose stop rondas" >&2
        exit 75
    fi

    # Todo se hace en una base nueva; la actual no se toca hasta que esté completa.
    sql -c "CREATE DATABASE $nueva OWNER cotejo"
    trap 'sql -c "DROP DATABASE IF EXISTS '"$nueva"'"' EXIT
    docker compose exec -T postgres pg_restore -U postgres --exit-on-error -d "$nueva" < "$archivo"
    echo "Notas: $(docker compose exec -T postgres psql --no-psqlrc -qAt -v ON_ERROR_STOP=1 -U postgres -d "$nueva" -c 'SELECT count(*) FROM notas')"
    # La clave ya está en el contenedor; aquí solo se cambia el nombre de la base.
    # shellcheck disable=SC2016  # lo expande el sh del contenedor
    docker compose run --rm -T --no-deps rondas \
        sh -c 'COTEJO_DB="${COTEJO_DB%/*}/$1" exec cotejo verificar' sh "$nueva" </dev/null \
        || echo "Aviso: \`verificar\` no quedó conforme; lee lo de arriba." >&2

    existe=$(sql -c "SELECT 1 FROM pg_database WHERE datname = 'cotejo'")
    if [[ -n $existe ]]; then
        # Sin conexiones nuevas, para que la web no impida el cambio de nombre.
        sql -c "ALTER DATABASE cotejo ALLOW_CONNECTIONS false"
        trap 'sql -c "ALTER DATABASE cotejo ALLOW_CONNECTIONS true" -c "DROP DATABASE IF EXISTS '"$nueva"'"' EXIT
        sql -c "SELECT pg_terminate_backend(pid, 10000) FROM pg_stat_activity WHERE datname = 'cotejo'" > /dev/null
        # Un solo -c es una sola transacción: o cambian los dos nombres o ninguno.
        sql -c "ALTER DATABASE cotejo RENAME TO $antes; ALTER DATABASE $nueva RENAME TO cotejo"
        trap - EXIT
        sql -c "ALTER DATABASE $antes ALLOW_CONNECTIONS true"
        echo "La anterior quedó en la base $antes"
    else
        sql -c "ALTER DATABASE $nueva RENAME TO cotejo"
        trap - EXIT
    fi
    web=$(docker compose ps -q --status running web)
    if [[ -n $web ]]; then
        docker compose restart web
    fi
    echo "Restaurada. Reanuda las rondas: docker compose start rondas"
}

case $modo in
sqlite) restaurar_sqlite ;;
compose) restaurar_compose ;;
*)
    echo "Uso: $0 sqlite|compose ARCHIVO" >&2
    exit 2
    ;;
esac
