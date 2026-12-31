#!/bin/sh
# Arranque de cada servicio del stack. HOME es la carpeta de la HMI (la misma ruta adentro y afuera).
set -e
export HOME="${HMI_HOME:?falta HMI_HOME}"
cd /opt/hmi
# Hermes de la HMI: sus datos en HMI_HOME/hermes; su entorno de dependencias viene en la imagen
if [ -n "${HMI_HERMES_HOME:-}" ]; then
  mkdir -p "$HMI_HERMES_HOME"
  [ -L "$HMI_HERMES_HOME/installs" ] || [ ! -e "$HMI_HERMES_HOME/installs" ] && ln -sfn /opt/hermes/seed/installs "$HMI_HERMES_HOME/installs"
  export HERMES_HOME="$HMI_HERMES_HOME"
fi
case "${1:-hmi}" in
  hmi)    exec python server.py ;;
  hermes)
    export HOME="$HERMES_HOME/home"            # la carpeta de la HMI no está en este contenedor
    mkdir -p "$HOME"
    python -m hmi.unblock antes || true
    python -m hmi.unblock &                    # si un corte dejó una charla frenada, la destraba
    exec hermes gateway run ;;
  guard)  exec python -m hmi.docker_guard ;;
  setup)  exec python -m hmi.installer ;;
  doctor) exec python -m hmi.doctor ;;
  *)      exec "$@" ;;
esac
