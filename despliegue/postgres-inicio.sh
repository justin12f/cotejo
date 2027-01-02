#!/usr/bin/env bash
# Lo ejecuta la imagen de Postgres una sola vez, con el volumen vacío: crea el
# usuario `cotejo` (sin privilegios), su base y la extensión.
set -euo pipefail

psql --no-psqlrc -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" <<'SQL'
\getenv clave COTEJO_PG_CLAVE
CREATE ROLE cotejo LOGIN PASSWORD :'clave';
CREATE DATABASE cotejo OWNER cotejo;
\connect cotejo
CREATE EXTENSION vector;
SQL
