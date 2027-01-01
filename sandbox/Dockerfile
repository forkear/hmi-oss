# Imagen de trabajo del equipo (hmi-sandbox): acá adentro corre todo el código de los proyectos
# (la terminal de los subagentes, OpenCode, los tests, los servidores de vista previa, npm/pip, y Chromium sin
# ventana para las capturas de `equipo captura`).
#
# Se construye en cada máquina con su usuario y sus rutas (sandbox/setup.sh), para que las carpetas de los
# proyectos tengan la MISMA ruta adentro y afuera: las tareas, los comandos y los mensajes no se traducen.
# Syndicoder (MIT, https://github.com/SampleBias/Syndicoder): el autor no publica el programa armado, se arma acá con la versión anotada
FROM rust:1-slim-trixie AS syndicoder
ARG SYNDICODER=""
# Sus dos topes fijos (cuánto lee por vez y cuánto recuerda) pasan a ser variables, con los mismos valores de fábrica: con un modelo
# grande no le alcanzan. Si algún día vienen en su programa, este parche no se aplica más.
COPY syndicoder-topes.patch /topes.patch
RUN mkdir -p /out; [ -z "$SYNDICODER" ] || { set -e; \
    apt-get update; apt-get install -y --no-install-recommends git ca-certificates; \
    git init -q /src; cd /src; git fetch -q --depth 1 https://github.com/SampleBias/Syndicoder "$SYNDICODER"; git checkout -q FETCH_HEAD; \
    grep -q SYN_CODER_HISTORY_TOKENS src/main.rs || git apply /topes.patch; \
    cargo build --release --locked -j 2; \
    mkdir -p /out/bin /out/share/doc/syndicoder; cp target/release/syn-coder /out/bin/; cp LICENSE /out/share/doc/syndicoder/; }

FROM nikolaik/python-nodejs:python3.13-nodejs22-slim
LABEL hmi.image=1

ARG HOST_HOME=/home/agente
ARG HOST_UID=1000
ARG HOST_GID=1000

RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl ca-certificates build-essential sqlite3 postgresql-client \
      ripgrep jq procps less \
      openscad \
      chromium fonts-dejavu-core fonts-noto-color-emoji \
 && rm -rf /var/lib/apt/lists/*
# Aparte, para no rehacer lo de arriba al actualizar. poppler: las páginas de un PDF como imagen, para verlo en la app
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils && rm -rf /var/lib/apt/lists/*
# Para programas de consola en otros lenguajes. Go, Rust, Java y .NET pesan mucho más: se instalan a pedido (hmi/languages.py)
RUN apt-get update && apt-get install -y --no-install-recommends php-cli ruby lua5.4 cmake libncurses-dev bc xz-utils file && rm -rf /var/lib/apt/lists/*

# Para la terminal del proyecto: ver qué está corriendo y editar un archivo
RUN apt-get update && apt-get install -y --no-install-recommends htop nano && rm -rf /var/lib/apt/lists/*

# Usuario igual al de la máquina (los archivos que crea quedan a su nombre). La imagen base trae "pn" con uid 1000.
RUN set -e; \
    if getent passwd "$HOST_UID" >/dev/null; then \
      old="$(getent passwd "$HOST_UID" | cut -d: -f1)"; usermod -d "$HOST_HOME" -l agente "$old"; \
    else useradd -u "$HOST_UID" -o -d "$HOST_HOME" -s /bin/bash agente; fi; \
    mkdir -p "$HOST_HOME/equipo/proyectos" "$HOST_HOME/.cache" "$HOST_HOME/.config/opencode" "$HOST_HOME/.local/share/opencode"; \
    chown -R "$HOST_UID:$HOST_GID" "$HOST_HOME"; \
    # Hermes arranca la terminal en /root cuando la carpeta de la tarea es "de la máquina" (/home/...): que /root
    # sea el home del agente y no una carpeta sin permisos (las reglas de cada tarea igual hacen `cd <carpeta>`).
    rm -rf /root && ln -s "$HOST_HOME" /root

# Los .venv creados antes en la máquina apuntan a /usr/bin/python3.13: que también exista acá (misma versión).
RUN for n in python3.13 python3; do [ -e /usr/bin/$n ] || ln -s /usr/local/bin/python3.13 /usr/bin/$n; done

# npm: no correr los scripts de instalación de los paquetes (por ahí entra casi todo el malware de npm).
# Si un paquete de verdad lo necesita: `npm rebuild <paquete>` (queda a la vista en la terminal).
# pytest para las verificaciones de `equipo programar` en proyectos sin .venv propio.
RUN pip install --no-cache-dir pytest

# OpenCode (MIT) dentro de la imagen cuando se instala con el stack; si no, se monta el de la máquina. Trae dos copias del programa
# (200 MB cada una) y al instalarse elige la que va con este procesador: queda solo esa.
ARG OPENCODE_VERSION=""
RUN if [ -n "$OPENCODE_VERSION" ]; then set -e; npm install -g "opencode-ai@$OPENCODE_VERSION"; npm cache clean --force; \
      rm -rf "$(npm root -g)"/opencode-ai/node_modules; opencode --version; fi

ARG SYNDICODER=""
COPY --from=syndicoder /out/ /usr/local/
LABEL hmi.syndicoder=$SYNDICODER

RUN printf 'ignore-scripts=true\naudit=true\nfund=false\nupdate-notifier=false\n' > /usr/local/etc/npmrc \
 && git config --system init.defaultBranch main \
 && git config --system safe.directory '*'

COPY forward.py /usr/local/bin/sandbox-forward
COPY git-hmi /usr/local/bin/git
COPY git-hmi.py /usr/local/lib/hmi-git.py
RUN chmod 755 /usr/local/bin/sandbox-forward /usr/local/bin/git

ENV HOME=$HOST_HOME \
    HTTP_PROXY=http://proxy:3128 HTTPS_PROXY=http://proxy:3128 \
    http_proxy=http://proxy:3128 https_proxy=http://proxy:3128 \
    NO_PROXY=localhost,127.0.0.1,proxy,postgres no_proxy=localhost,127.0.0.1,proxy,postgres \
    PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 \
    HMI_IN_SANDBOX=1 SYN_CODER_STATE_DIR=/tmp/syn-coder NODE_USE_ENV_PROXY=1 NODE_OPTIONS=--disable-warning=UNDICI-EHPA \
    PATH=$PATH:/opt/lang/go/bin:/opt/lang/rust/bin:/opt/lang/java/bin:/opt/lang/csharp \
    GOPATH=$HOST_HOME/.cache/go GOCACHE=$HOST_HOME/.cache/go/build GOTOOLCHAIN=local GOTELEMETRY=off CARGO_HOME=$HOST_HOME/.cache/rust \
    DOTNET_ROOT=/opt/lang/csharp NUGET_PACKAGES=$HOST_HOME/.cache/csharp DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 DOTNET_SKIP_WORKLOAD_INTEGRITY_CHECK=1 DOTNET_GENERATE_ASPNET_CERTIFICATE=false \
    MSBUILDDISABLENODEREUSE=1 DOTNET_CLI_USE_MSBUILD_SERVER=0 UseSharedCompilation=false
USER $HOST_UID:$HOST_GID
WORKDIR $HOST_HOME
CMD ["sleep", "infinity"]
