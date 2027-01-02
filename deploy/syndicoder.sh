#!/usr/bin/env bash
# Cambiar la versión de Syndicoder, con vuelta atrás. Se usa por ./hmictl:
#   ./hmictl actualizar syndicoder   ·   ./hmictl volver syndicoder
#
# El autor no publica versiones numeradas ni el programa armado: la nueva es su último cambio, y se arma acá. Queda aparte
# (hmi-sandbox:prueba) hasta que pasa una prueba con tu modelo; recién ahí la usan los agentes. La HMI no se corta.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
REPO="https://github.com/SampleBias/Syndicoder"; NUEVO=hmi-sandbox:prueba
CASA="$(env_de HMI_HOME)"
[ -n "$CASA" ] || { echo "$(L "falta HMI_HOME" "HMI_HOME is missing")" >&2; exit 1; }

ESTADO_EN=estado-syndicoder; CONTADO=1
paso() { printf '\n\033[96m▸ %s\033[0m\n' "$1"; CONTADO=; avanza "${@:2}"; estado_app actualizando "$1"; }
falla() { printf '\033[95m✗ %s\033[0m\n' "$1" >&2; CONTADO=1; estado_app fallo "$1"; exit 1; }
listo() { printf '\n\033[96m✓ %s\033[0m\n' "$1"; CONTADO=1; estado_app listo "$1"; }
terminar() {
  docker rmi "$NUEVO" >/dev/null 2>&1 || true
  [ -n "$CONTADO" ] || estado_app fallo "$(L "La actualización de Syndicoder se cortó: seguís con la que tenías." "The Syndicoder update was cut short: you're still on the one you had.")"
}
trap terminar EXIT
libre_gb() { df -Pk "$1" | awk 'NR==2{print int($4/1048576)}'; }
armar() { SYNDICODER_ELEGIDO="$1" HMI_SANDBOX_IMG="$NUEVO" deploy/construir.sh trabajo; }
poner() {       # poner versión anterior
  docker tag "$NUEVO" hmi-sandbox:1
  poner_env SYNDICODER "$1"; poner_env SYNDICODER_BASE "$(version_de SYNDICODER)"; poner_env SYNDICODER_ANTERIOR "$2"
  limpiar_imagenes >/dev/null 2>&1 || true
}
AHORA="$(docker image inspect --format '{{index .Config.Labels "hmi.syndicoder"}}' hmi-sandbox:1 2>/dev/null || true)"
es_version "$AHORA" || AHORA=""
SEGUIS="$(L "Seguís con la que tenías" "You're still on the one you had")"

case "${1:-}" in
  actualizar)
    paso "$(L "Busco la última versión" "Looking for the latest version")" 0 3 5
    NUEVA="$(timeout 60 git ls-remote "$REPO" HEAD | awk '$2=="HEAD"{print $1}')" || NUEVA=""
    es_version "$NUEVA" || falla "$(L "No pude consultar la última versión de Syndicoder" "I couldn't check the latest Syndicoder version")"
    [ "$NUEVA" != "$AHORA" ] || { listo "$(L "Ya tenés la última versión de Syndicoder." "You already have the latest Syndicoder.")"; exit 0; }
    [ "$(libre_gb "$CASA")" -ge 5 ] || falla "$(L "Hacen falta 5 GB libres y hay $(libre_gb "$CASA"). Liberá espacio en Más → Servidores → HMI." "5 GB free are needed and there are $(libre_gb "$CASA"). Free up space in More → Servers → HMI.")"
    paso "$(L "Lo armo en esta máquina, sin tocar el que usás" "Building it on this machine, without touching the one you use")" 3 70 240
    armar "$NUEVA" || falla "$(L "La versión nueva no se pudo armar con los ajustes de la HMI. $SEGUIS." "The new version couldn't be built with HMI's settings. $SEGUIS.")"
    paso "$(L "Lo pruebo con una tarea chiquita y tu modelo" "Testing it with a tiny task and your model")" 70 99 90
    MOTIVO="$(timeout 700 docker exec hmi-app /opt/hmi/deploy/entry.sh python -m hmi.coders.syndicoder probar "$NUEVO" 2>&1)" \
      || falla "$(L "No pasó la prueba" "It didn't pass the test"): $(printf '%s' "$MOTIVO" | tail -1 | cut -c1-200). $SEGUIS."
    poner "$NUEVA" "$AHORA"
    listo "$(L "Syndicoder quedó en su última versión." "Syndicoder is now on its latest version.")" ;;
  volver)
    ANT="$(env_de SYNDICODER_ANTERIOR)"
    es_version "$ANT" || falla "$(L "No hay una versión anterior guardada" "There's no previous version saved")"
    paso "$(L "Vuelvo a la versión anterior" "Going back to the previous version")" 5 99 120
    armar "$ANT" || falla "$(L "No pude armar la anterior. $SEGUIS." "I couldn't build the previous one. $SEGUIS.")"
    poner "$ANT" ""
    listo "$(L "Syndicoder volvió a la versión anterior." "Syndicoder is back on the previous version.")" ;;
  *) echo "$(L "Uso: ./hmictl actualizar syndicoder · ./hmictl volver syndicoder" "Usage: ./hmictl update syndicoder · ./hmictl rollback syndicoder")" >&2; exit 2 ;;
esac
