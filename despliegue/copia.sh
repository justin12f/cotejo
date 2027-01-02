#!/usr/bin/env bash
# Copia de seguridad. Se puede hacer con una ronda en curso.
#
#   despliegue/copia.sh sqlite     # el archivo de COTEJO_DB (cotejo.db)
#   despliegue/copia.sh compose    # el Postgres de compose.yaml
#
#   COTEJO_COPIAS         carpeta (~/.local/share/cotejo/copias)
#   COTEJO_COPIAS_MAX     cuántas conservar de cada tipo (14)
set -euo pipefail
umask 077  # las copias llevan el texto completo de las notas

modo=${1:-}
carpeta=$(realpath -m "${COTEJO_COPIAS:-${XDG_DATA_HOME:-$HOME/.local/share}/cotejo/copias}")
maximo=${COTEJO_COPIAS_MAX:-14}
raiz=$(dirname "$(dirname "$(realpath "$0")")")
if ! [[ $maximo =~ ^[1-9][0-9]*$ ]]; then
    echo "COTEJO_COPIAS_MAX debe ser un entero mayor que 0." >&2
    exit 2
fi

mkdir -p "$carpeta"
temporal=$(mktemp -d "$carpeta/.parcial-XXXXXX")
trap 'rm -rf -- "$temporal"' EXIT
fecha=$(date -u +%Y%m%dT%H%M%SZ)

case $modo in
sqlite)
    base=${COTEJO_DB:-cotejo.db}
    if [[ $base == postgres://* || $base == postgresql://* ]]; then
        echo "COTEJO_DB es Postgres: usa el modo compose, o pg_dump si es otro servidor." >&2
        exit 2
    fi
    nombre=cotejo-$fecha.db.gz
    # La copia en línea de SQLite: cp podría tomarla a medio escribir.
    python3 -I - "$base" "$temporal/cotejo.db" <<'PY'
import sqlite3
import sys
from pathlib import Path

origen = Path(sys.argv[1]).resolve()
if not origen.is_file():
    sys.exit(f"No existe la base {origen}")
fuente = sqlite3.connect(f"{origen.as_uri()}?mode=ro", uri=True, timeout=60)
copia = sqlite3.connect(sys.argv[2])
fuente.backup(copia)
estado = copia.execute("PRAGMA integrity_check").fetchone()[0]
if estado != "ok":
    sys.exit(f"La copia no está íntegra: {estado}")
notas = copia.execute("SELECT count(*) FROM notas").fetchone()[0]
copia.close()
print(f"Notas: {notas}")
PY
    gzip -c "$temporal/cotejo.db" > "$temporal/$nombre"
    ;;
compose)
    nombre=cotejo-$fecha.dump
    cd "$raiz"
    docker compose exec -T postgres pg_dump -U postgres -Fc cotejo > "$temporal/$nombre"
    # Que el índice se lea no prueba que restaure: eso lo prueba restaurar.sh.
    docker compose exec -T postgres pg_restore --list < "$temporal/$nombre" | grep 'TABLE DATA public notas ' > /dev/null
    ;;
*)
    echo "Uso: $0 sqlite|compose" >&2
    exit 2
    ;;
esac

(cd "$temporal" && sha256sum "$nombre" > "$nombre.sha256")
# Primero la suma: una copia con nombre definitivo siempre tiene la suya.
mv -- "$temporal/$nombre.sha256" "$carpeta/"
mv -- "$temporal/$nombre" "$carpeta/"
echo "Copia: $carpeta/$nombre"

# El nombre lleva la fecha: en orden alfabético, las más nuevas al final.
shopt -s nullglob
patron='[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z'
# shellcheck disable=SC2206  # el patrón debe expandirse
copias=("$carpeta"/cotejo-$patron."${nombre#*.}")
for ((i = 0; i < ${#copias[@]} - maximo; i++)); do
    rm -f -- "${copias[i]}" "${copias[i]}.sha256"
    echo "Borrada por antigua: ${copias[i]}"
done
