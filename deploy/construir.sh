#!/usr/bin/env bash
# Construye las imágenes de la HMI con las versiones de deploy/versions (o la de Hermes elegida con
# `./hmictl actualizar hermes`, anotada en deploy/.env).
#   deploy/construir.sh [app|trabajo|todo]     (HMI_TAG=… para no pisar la que está en uso)
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
QUE="${1:-todo}"
TAG="${HMI_TAG:-$(cat VERSION 2>/dev/null || echo dev)}"
IDS=(--build-arg HMI_UID="$(id -u)" --build-arg HMI_GID="$(id -g)")

if [ "$QUE" != trabajo ]; then
  elegir_hermes
  # hmi.hermes dice cómo se armó: si eso cambió, se vuelve a armar la misma versión (una vez, y baja unas cosas de internet)
  ARMADO="$(sed -n 's/^LABEL .*hmi\.hermes=\([0-9]*\).*/\1/p' deploy/Dockerfile 2>/dev/null || true)"
  TENGO="$(docker image inspect --format 'v{{index .Config.Labels "hmi.hermes"}}' "hmi-hermes:$HERMES_REF" 2>/dev/null || true)"
  if [ "$TENGO" != "v$ARMADO" ]; then
    docker build -q -f deploy/Dockerfile --target hermes -t "hmi-hermes:$HERMES_REF" "${IDS[@]}" \
      --build-arg HERMES_REF="$HERMES_REF" --build-arg HERMES_COMMIT="$HERMES_COMMIT" . >/dev/null \
      || { [ -n "$TENGO" ] && echo "$(L "No pude volver a armar Hermes: sigue el que ya andaba" "I couldn't rebuild Hermes: the one that already worked stays")" >&2; }
  fi
  docker build -q -f deploy/Dockerfile -t "hmi:$TAG" "${IDS[@]}" --build-arg HERMES_IMAGE="hmi-hermes:$HERMES_REF" . >/dev/null
  [ -n "${HMI_TAG:-}" ] || docker tag "hmi:$TAG" hmi:latest
  echo "hmi:$TAG (app + Hermes $HERMES_REF)"
fi
if [ "$QUE" != app ]; then
  # con PostGIS y pgvector: la primera vez se compilan (unos minutos); después sale de la caché
  [ -n "${SYNDICODER_ELEGIDO:-}" ] || docker build -q -t hmi-postgres:17 sandbox/postgres >/dev/null
  CASA="${HMI_HOME:-$(env_de HMI_HOME)}"
  [ -n "$CASA" ] || { echo "$(L "falta HMI_HOME" "HMI_HOME is missing")" >&2; exit 1; }
  trabajo() {
    docker build -q -t "${HMI_SANDBOX_IMG:-hmi-sandbox:1}" --build-arg HOST_HOME="$CASA" --build-arg HOST_UID="$(id -u)" --build-arg HOST_GID="$(id -g)" \
      --build-arg OPENCODE_VERSION="$(version_de OPENCODE_VERSION)" --build-arg SYNDICODER="$1" sandbox >/dev/null
  }
  # deploy/syndicoder.sh está por probar una: se arma aparte, y si no sale no se pone otra en su lugar
  if [ -n "${SYNDICODER_ELEGIDO:-}" ]; then trabajo "$SYNDICODER_ELEGIDO"; exit; fi
  CON=" + Syndicoder"; QUIERO="$(elegir_syndicoder)"
  ANTES="$(docker image inspect --format '{{index .Config.Labels "hmi.syndicoder"}}' hmi-sandbox:1 2>/dev/null || true)"
  if ! trabajo "$QUIERO"; then           # es opcional: si no se pudo armar, queda la versión que andaba o la HMI sigue sin él
    if [ -n "$ANTES" ] && [ "$ANTES" != "$QUIERO" ] && trabajo "$ANTES"; then
      echo "$(L "La versión nueva de Syndicoder no se pudo armar: queda la que ya andaba" "The new Syndicoder version couldn't be built: the one that already worked stays")" >&2
    else
      CON=""; trabajo ""
      echo "$(L "Syndicoder no se pudo armar: la HMI anda igual, con OpenCode" "Syndicoder couldn't be built: HMI works the same, with OpenCode")" >&2
    fi
  fi
  echo "hmi-sandbox:1 ($(L "trabajo de los agentes, con" "where the agents work, with") OpenCode $(version_de OPENCODE_VERSION)$CON)"
fi
