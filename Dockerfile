# syntax=docker/dockerfile:1
# Imagen de Cotejo: capturas, comandos y web. Corre sin root.
# Para subir de versión cambia juntas la etiqueta y su suma (docs/despliegue.md).

ARG PYTHON=python:3.13.18-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f

# Las sumas son las del SHA256SUMS de la versión. Si el archivo no coincide, la
# construcción falla.
FROM scratch AS descarga-amd64
ADD --checksum=sha256:ec768f4ebe0148c32985e62114397a86974691e9f0364d14b24057aab4df1bdd \
    https://github.com/h4ckf0r0day/obscura/releases/download/v0.3.0/obscura-x86_64-linux.tar.gz /obscura.tar.gz

FROM scratch AS descarga-arm64
ADD --checksum=sha256:36175040350220dcb4b73624b5b056aa975b6fcb4a455f1e58ace0bcf7366082 \
    https://github.com/h4ckf0r0day/obscura/releases/download/v0.3.0/obscura-aarch64-linux.tar.gz /obscura.tar.gz

ARG TARGETARCH
FROM descarga-${TARGETARCH} AS descarga

FROM ${PYTHON} AS construccion
COPY --from=descarga /obscura.tar.gz /tmp/
RUN mkdir /opt/obscura \
    && tar -xzf /tmp/obscura.tar.gz -C /opt/obscura --no-same-owner obscura obscura-worker
WORKDIR /fuente
COPY despliegue/restricciones.txt /tmp/
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# Nada se instala sin que coincida su suma.
RUN python -m venv /opt/cotejo \
    && /opt/cotejo/bin/pip install --only-binary :all: --require-hashes -r /tmp/restricciones.txt
COPY pyproject.toml LICENSE ./
COPY cotejo ./cotejo
# Sin índice: todo sale de restricciones.txt. `pip check` no mira los extras; si
# falta algo de la web o de Postgres lo nota prueba-local.sh.
RUN /opt/cotejo/bin/pip install --no-index --no-deps --no-build-isolation '.[web,postgres]' \
    && /opt/cotejo/bin/pip uninstall --yes setuptools \
    && /opt/cotejo/bin/pip check

FROM ${PYTHON}
# Identificador fijo: los volúmenes conservan el dueño entre versiones.
RUN groupadd --gid 10001 cotejo \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin cotejo \
    && install -d -o cotejo -g cotejo /estado
COPY --from=construccion /opt/obscura /opt/obscura
COPY --from=construccion /opt/cotejo /opt/cotejo
COPY despliegue/ronda.sh despliegue/rondas.sh despliegue/historico.sh /opt/despliegue/
COPY fuentes.toml /app/fuentes.toml
ENV PATH=/opt/cotejo/bin:/opt/obscura:/opt/despliegue:/usr/local/bin:/usr/bin:/bin \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    COTEJO_FUENTES=/app/fuentes.toml COTEJO_CANDADO=/estado/ronda.lock
WORKDIR /app
USER 10001:10001
CMD ["cotejo", "--help"]
