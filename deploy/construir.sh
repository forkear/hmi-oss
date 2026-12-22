#!/usr/bin/env bash
# Construye las imágenes de la HMI con las versiones de deploy/versions (o la de Hermes elegida con
# `./hmictl actualizar hermes`, anotada en deploy/.env) y borra las propias que quedaron reemplazadas.
#   deploy/construir.sh [app|trabajo|todo]     (HMI_TAG=… para no pisar la que está en uso)
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
QUE="${1:-todo}"
TAG="${HMI_TAG:-$(cat VERSION 2>/dev/null || echo dev)}"
IDS=(--build-arg HMI_UID="$(id -u)" --build-arg HMI_GID="$(id -g)")

if [ "$QUE" != trabajo ]; then
  elegir_hermes
  if ! docker image inspect "hmi-hermes:$HERMES_REF" >/dev/null 2>&1; then
    docker build -q -f deploy/Dockerfile --target hermes -t "hmi-hermes:$HERMES_REF" "${IDS[@]}" \
      --build-arg HERMES_REF="$HERMES_REF" --build-arg HERMES_COMMIT="$HERMES_COMMIT" . >/dev/null
  fi
  docker build -q -f deploy/Dockerfile -t "hmi:$TAG" "${IDS[@]}" --build-arg HERMES_IMAGE="hmi-hermes:$HERMES_REF" . >/dev/null
  [ -n "${HMI_TAG:-}" ] || docker tag "hmi:$TAG" hmi:latest
  echo "hmi:$TAG (app + Hermes $HERMES_REF)"
fi
if [ "$QUE" != app ]; then
  CASA="${HMI_HOME:-$(env_de HMI_HOME)}"
  [ -n "$CASA" ] || { echo "falta HMI_HOME" >&2; exit 1; }
  docker build -q -t hmi-sandbox:1 --build-arg HOST_HOME="$CASA" --build-arg HOST_UID="$(id -u)" --build-arg HOST_GID="$(id -g)" \
    --build-arg HMI_DIR=/opt/hmi --build-arg OPENCODE_VERSION="$(version_de OPENCODE_VERSION)" sandbox >/dev/null
  echo "hmi-sandbox:1 (trabajo de los agentes, con OpenCode $(version_de OPENCODE_VERSION))"
fi
