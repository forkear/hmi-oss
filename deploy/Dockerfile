# Imagen del stack de la HMI: la app, su propio Hermes Agent (versión fija) y el guardián de Docker.
# Los mismos archivos sirven para los servicios hmi, hermes, equipo y guard (ver deploy/compose.yaml).
#
#   docker build -f deploy/Dockerfile -t hmi:latest .
FROM python:3.13-slim-trixie

ARG HERMES_REPO=https://github.com/NousResearch/hermes-agent.git
ARG HERMES_REF=v1.0.5
ARG HERMES_COMMIT=e84079c39520fd83a678a41cbeaab2c01dc4c114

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

# Hermes Agent con su instalador oficial, en /opt/hermes. Sus datos (perfiles, tablero, memoria) NO van acá:
# van en HERMES_HOME, la carpeta de la HMI en la máquina.
ENV HERMES_RUNTIME_DIR=/opt/hermes/tools
USER $HMI_UID:$HMI_GID
RUN git clone --depth 1 --branch "$HERMES_REF" "$HERMES_REPO" /opt/hermes/hermes-agent \
 && test "$(git -C /opt/hermes/hermes-agent rev-parse HEAD)" = "$HERMES_COMMIT" \
 && for stage in prerequisites venv python-deps products complete; do \
      HOME=/opt/hermes/install-home bash /opt/hermes/hermes-agent/scripts/install.sh --stage "$stage" \
        --dir /opt/hermes/hermes-agent --hermes-home /opt/hermes/seed \
        --non-interactive --skip-browser --skip-computer-use --no-gateway-service || exit 1; \
    done \
 && find /opt/hermes/seed -mindepth 1 -maxdepth 1 ! -name installs -exec rm -rf {} + \
 && rm -rf /opt/hermes/install-home /opt/hermes/hermes-agent/tests /opt/hermes/hermes-agent/.git \
 && chmod -R a+rX /opt/hermes
USER root
RUN ln -sf /opt/hermes/hermes-agent/.hermes/bin/hermes /usr/local/bin/hermes
# Su entorno de dependencias queda en la imagen (/opt/hermes/seed/installs); entry.sh lo enlaza en HERMES_HOME.
RUN mkdir -p /tmp/h && ln -s /opt/hermes/seed/installs /tmp/h/installs \
 && HERMES_HOME=/tmp/h hermes --version && rm -rf /tmp/h

# La HMI
WORKDIR /opt/hmi
COPY requirements.txt .
# PyTorch (lo usa el reconocimiento de voz local) en su versión para CPU: la de CUDA pesa varios GB y en Mac no sirve
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir -r requirements.txt \
 && pip uninstall -y triton          # solo sirve con GPU NVIDIA (~1 GB); Whisper anda igual en CPU
COPY hmi ./hmi
COPY public ./public
COPY hermes ./hermes
COPY scripts ./scripts
COPY sandbox ./sandbox
COPY deploy ./deploy
COPY server.py LICENSE THIRD-PARTY-LICENSES.md README.md ./
RUN chmod -R a+rX /opt/hmi && ln -sf /opt/hmi/scripts/equipo /usr/local/bin/equipo

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HMI_STACK=1 \
    DOCKER_HOST=unix:///run/hmi-docker/docker.sock
ENTRYPOINT ["/usr/bin/tini", "--", "/opt/hmi/deploy/entry.sh"]
CMD ["hmi"]
