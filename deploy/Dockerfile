# Imagen del stack de la HMI: la app, su propio Hermes Agent (versión fija) y el guardián de Docker.
# Los mismos archivos sirven para los servicios hmi, hermes, equipo y guard (ver deploy/compose.yaml).
#
#   docker build -f deploy/Dockerfile -t hmi:latest .
# Hermes se arma aparte y se copia solo el resultado, ya achicado, a hmi-hermes:<versión>: la app se construye encima
# (comparten el espacio) y la versión anterior queda guardada para poder volver. Las versiones salen de deploy/versions:
# no la construyas a mano, usá deploy/construir.sh.
ARG HERMES_IMAGE=hermes
FROM python:3.13-slim-trixie AS base
RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl ca-certificates docker-cli openssh-client openssl procps tini \
      xz-utils ffmpeg libsndfile1 \
 && rm -rf /var/lib/apt/lists/*
# El usuario de la máquina (lo pasa ./instalar): Hermes se instala a su nombre porque escribe su estado
# (bloqueos, entornos) en ejecución, y los servicios corren con ese usuario.
ARG HMI_UID=1000
ARG HMI_GID=1000
RUN groupadd -o -g "$HMI_GID" hmi && useradd -o -u "$HMI_UID" -g "$HMI_GID" -M -d /opt/hermes/install-home hmi \
 && mkdir -p /opt/hermes && chown "$HMI_UID:$HMI_GID" /opt/hermes
# Hermes Agent queda en /opt/hermes. Sus datos (perfiles, tablero, memoria) NO van acá:
# van en HERMES_HOME, la carpeta de la HMI en la máquina.
ENV HERMES_RUNTIME_DIR=/opt/hermes/tools

# ---------------------------------------------------------------- Hermes, con su instalador oficial
FROM base AS hermes-build
ARG HERMES_REPO=https://github.com/NousResearch/hermes-agent.git
ARG HERMES_REF
ARG HERMES_COMMIT
USER $HMI_UID:$HMI_GID
RUN test -n "$HERMES_REF" && test -n "$HERMES_COMMIT" \
 && git clone --depth 1 --branch "$HERMES_REF" "$HERMES_REPO" /opt/hermes/hermes-agent \
 && test "$(git -C /opt/hermes/hermes-agent rev-parse HEAD)" = "$HERMES_COMMIT" \
 && for stage in prerequisites venv python-deps products complete; do \
      HOME=/opt/hermes/install-home bash /opt/hermes/hermes-agent/scripts/install.sh --stage "$stage" \
        --dir /opt/hermes/hermes-agent --hermes-home /opt/hermes/seed \
        --non-interactive --skip-browser --skip-computer-use --no-gateway-service || exit 1; \
    done \
 && find /opt/hermes/seed -mindepth 1 -maxdepth 1 ! -name installs -exec rm -rf {} + \
 && rm -rf /opt/hermes/install-home /opt/hermes/hermes-agent/tests /opt/hermes/hermes-agent/.git
# Para usar Claude con su formato propio (guarda en caché lo repetido: sale más barato) Hermes necesita una biblioteca que
# instala en la primera charla, y acá no podría. «pm gc» borra el entorno de antes, que queda repetido
# (~480 MB); si lo deja, se borra acá: el que se usa es el que nombra facts.json.
RUN mkdir /tmp/h && ln -s /opt/hermes/seed/installs /tmp/h/installs && cd /opt/hermes/hermes-agent \
 && export HOME=/tmp/h HERMES_HOME=/tmp/h PATH="/opt/hermes/hermes-agent/.hermes/bin:$PATH" \
 && printf 'from pm import ensure_import\nensure_import("anthropic")\n' > hmi_extra.py && hermes --run-module hmi_extra \
 && echo 'import anthropic' > hmi_extra.py && hermes --run-module hmi_extra && hermes pm gc \
 && for d in /opt/hermes/seed/installs/*/environments/*; do f="${d%/environments/*}/facts.json"; \
      if grep -q '/environments/[^"]*/venv"' "$f" && ! grep -qF "/environments/${d##*/}/venv\"" "$f"; then rm -rf "$d"; fi; done \
 && hermes --run-module hmi_extra && rm hmi_extra.py && rm -rf /tmp/h
# Lo que la HMI no usa (~1,1 GB): las interfaces gráficas de Hermes y sus paquetes de JavaScript, y su ffmpeg,
# que se reemplaza por el del sistema. pnpm queda: Hermes avisa que la instalación está rota si falta.
RUN cd /opt/hermes/hermes-agent && rm -rf node_modules web/node_modules ui-tui/node_modules apps website contributors tests-js evals \
 && rm -rf /opt/hermes/tools/node-*/include /opt/hermes/tools/ffmpeg-*/doc \
 && for f in /opt/hermes/tools/ffmpeg-*/bin/*; do \
      n="$(basename "$f")"; if [ -x "/usr/bin/$n" ]; then ln -sf "/usr/bin/$n" "$f"; fi; done \
 && chmod -R a+rX /opt/hermes

FROM base AS hermes
# hmi.hermes: cómo se armó. Si cambia, deploy/construir.sh la vuelve a armar aunque la versión de Hermes sea la misma
LABEL hmi.image=1 hmi.hermes=2
COPY --from=hermes-build --chown=$HMI_UID:$HMI_GID /opt/hermes /opt/hermes
# Su entorno de dependencias queda en la imagen (/opt/hermes/seed/installs); entry.sh lo enlaza en HERMES_HOME.
RUN ln -sf /opt/hermes/hermes-agent/.hermes/bin/hermes /usr/local/bin/hermes \
 && mkdir -p /tmp/h && ln -s /opt/hermes/seed/installs /tmp/h/installs \
 && HERMES_HOME=/tmp/h hermes --version && rm -rf /tmp/h

# ---------------------------------------------------------------- la imagen final
FROM ${HERMES_IMAGE}
LABEL hmi.image=1
WORKDIR /opt/hmi
COPY requirements.txt .
# gpg: los backups en otro disco van cifrados en un formato que se abre también sin la HMI
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends gpg gpg-agent >/dev/null && rm -rf /var/lib/apt/lists/*
# El reconocimiento de voz local usa faster-whisper (el mismo modelo de Whisper, sin PyTorch: ~1,5 GB menos)
# pyarrow (la memoria larga) trae conectores a las nubes de Amazon, Google y Microsoft que nadie usa: ~90 MB. Se prueba que siga entera.
RUN pip install --no-cache-dir -r requirements.txt \
 && cd "$(python -c 'import os, pyarrow; print(os.path.dirname(pyarrow.__file__))')" \
 && rm -rf tests include libarrow_flight* libarrow_s3* libarrow_gcs* libarrow_azure* _flight.* _s3fs.* _gcsfs.* _azurefs.* \
 && cd / && python -c "import lancedb, pyarrow.compute, pyarrow.feather, pyarrow.dataset, pyarrow.parquet"

# El modelo que pasa textos a vectores, para buscar en lo que sabemos (Bekko A25M, licencia MIT): viene en la imagen y anda sin internet
ARG VECTORS=https://huggingface.co/hotchpotch/bekko-embedding-v1-a25m/resolve/44f0b8af0f487acd0ccf1a7cb7ae7a29a6dfc09c
RUN python -c "import hashlib, os, sys, urllib.request as u; os.makedirs('/opt/hmi-vectores'); [(u.urlretrieve(sys.argv[1] + '/' + f, d := '/opt/hmi-vectores/' + os.path.basename(f)), os.chmod(d, 0o644), hashlib.sha256(open(d, 'rb').read()).hexdigest() == h or sys.exit('no es el archivo esperado: ' + f)) for f, h in (a.split('=') for a in sys.argv[2:])]" \
  "$VECTORS" onnx/model.onnx=d676a3d4f769e63de4bf6778068761eced1721f29b1b6909e94b3f9544e2edd3 tokenizer.json=8bd47075711f75a143d1b78e01a41cc65c1c591b00d3cfeffc23db07adce1392

# La HMI
COPY hmi ./hmi
COPY casa/__init__.py casa/ficha.py casa/maquina.py casa/medir.py casa/mirar.py casa/vinculo.py ./casa/
COPY public ./public
COPY hermes ./hermes
COPY scripts ./scripts
COPY sandbox ./sandbox
COPY deploy ./deploy
COPY server.py VERSION LICENSE THIRD-PARTY-LICENSES.md README.md GUIA.md EQUIPO.md TECNICO.md HOJA-DE-RUTA.md ./
COPY docs/en ./docs/en
COPY docs/manual/*.pdf ./docs/manual/
RUN chmod -R a+rX /opt/hmi && ln -sf /opt/hmi/scripts/equipo /usr/local/bin/equipo

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HMI_STACK=1 \
    DOCKER_HOST=unix:///run/hmi-docker/docker.sock
ENTRYPOINT ["/usr/bin/tini", "--", "/opt/hmi/deploy/entry.sh"]
CMD ["hmi"]
