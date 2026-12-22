#!/usr/bin/env bash
# Cambiar la versión de Hermes de la HMI, con vuelta atrás. Se usa por ./hmictl:
#   ./hmictl actualizar hermes [vX.Y.Z]   ·   ./hmictl volver hermes
#
# Actualizar: 1) arma la imagen nueva sin tocar la que corre; 2) la prueba con una copia de los datos, sin red;
# 3) si pasa, para la HMI, guarda una copia de los datos y cambia; 4) si después no arranca, vuelve sola.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
DC=(docker compose -f deploy/compose.yaml --env-file deploy/.env)
REPO="https://github.com/NousResearch/hermes-agent.git"
CASA="$(env_de HMI_HOME)"; VERSION="$(cat VERSION)"
RESP="$CASA/respaldos"; COPIA="$RESP/hermes-antes.tar"; PRUEBA="$RESP/prueba-hermes"
[ -n "$CASA" ] && [ -d "$CASA/hermes" ] || { echo "$(L "no encuentro los datos de Hermes de la HMI" "I can't find the HMI's Hermes data")" >&2; exit 1; }

paso() { printf '\n\033[96m▸ %s\033[0m\n' "$1"; }
falla() { printf '\033[95m✗ %s\033[0m\n' "$1" >&2; exit 1; }
seguir() { [ "${HMI_SI:-}" = 1 ] && return 0; local r; read -r -p "$1 $(L "[s/N]" "[y/N]") " r </dev/tty; [[ "$r" =~ ^[sSyY] ]]; }
libre_gb() { df -Pk "$1" | awk 'NR==2{print int($4/1048576)}'; }

ocupada() {
  docker exec -i hmi-app python - <<'P' 2>/dev/null || true
import sqlite3
from hmi.config import settings
c = sqlite3.connect(f"file:{settings.hermes_home / 'kanban.db'}?mode=ro", uri=True, timeout=5)
n = c.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('running', 'claimed')").fetchone()[0]
print(n or "")
P
}
sin_tareas() {
  local n; n="$(ocupada)"
  [ -z "$n" ] || falla "$(L "hay $n tarea(s) en curso: esperá a que terminen o pausalas en la app, y probá de nuevo" "there are $n task(s) in progress: wait for them to finish or pause them in the app, and try again")"
}
sana() {      # ¿responden Hermes y la app?
  local i
  for i in $(seq 1 60); do
    if docker exec hmi-app python -c "
import sys, httpx
from hmi.config import settings
sys.exit(0 if httpx.get(settings.hermes_url + '/health', headers={'Authorization': 'Bearer ' + settings.hermes_key}, timeout=4).status_code == 200 else 1)" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  return 1
}
anotar() { poner_env HERMES_REF "$1"; poner_env HERMES_COMMIT "$2"; poner_env HERMES_BASE "$(version_de HERMES_REF)"; }
restaurar() { # deja los datos de Hermes como en la copia; los de ahora quedan en respaldos/hermes-descartado
  rm -rf "$RESP/hermes-descartado" "$RESP/.nuevo"; mkdir -p "$RESP/.nuevo"
  tar -C "$RESP/.nuevo" -xf "$COPIA"
  [ -f "$RESP/.nuevo/hermes/config.yaml" ] || falla "$(L "la copia de los datos está incompleta: no toco nada" "the copy of the data is incomplete: nothing was touched")"
  mv "$CASA/hermes" "$RESP/hermes-descartado"
  mv "$RESP/.nuevo/hermes" "$CASA/hermes"; rm -rf "$RESP/.nuevo"
}
poner_imagen() { unset HERMES_REF HERMES_COMMIT; deploy/construir.sh app; }
parar() { "${DC[@]}" stop hmi equipo hermes >/dev/null 2>&1; }
subir() { "${DC[@]}" up -d >/dev/null 2>&1; }

elegir_hermes; AHORA="$HERMES_REF"; AHORA_COMMIT="$HERMES_COMMIT"; unset HERMES_REF HERMES_COMMIT

case "${1:-}" in
  actualizar)
    paso "$(L "Versiones" "Versions")"
    TAGS="$(git ls-remote --tags "$REPO")" || falla "$(L "no pude consultar las versiones publicadas" "I couldn't check the published versions")"
    NUEVA="${2:-$(printf '%s\n' "$TAGS" | sed -nE 's#.*refs/tags/(v[0-9]+\.[0-9]+\.[0-9]+)$#\1#p' | sort -t. -k1.2,1n -k2,2n -k3,3n | tail -1)}"
    [[ "$NUEVA" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || falla "$(L "versión inválida: ${NUEVA:-ninguna}" "invalid version: ${NUEVA:-none}")"
    # una etiqueta anotada apunta a su commit en la línea ^{}
    COMMIT="$(printf '%s\n' "$TAGS" | awk -v t="refs/tags/$NUEVA" '$2==t"^{}"{c=$1} $2==t&&!c{b=$1} END{print c?c:b}')"
    [ -n "$COMMIT" ] || falla "$(L "no existe Hermes $NUEVA" "Hermes $NUEVA doesn't exist")"
    echo "$(L "Puesta: $AHORA · Nueva: $NUEVA" "Installed: $AHORA · New: $NUEVA")"
    [ "$NUEVA" != "$AHORA" ] || { echo "$(L "Ya la tenés." "You already have it.")"; exit 0; }
    [ "$(libre_gb "$CASA")" -ge 6 ] || falla "$(L "hacen falta 6 GB libres" "6 GB free are needed") ($(libre_gb "$CASA")): ./hmictl limpiar --cache"

    paso "$(L "Armo Hermes $NUEVA (tarda varios minutos; la HMI sigue andando)" "Building Hermes $NUEVA (it takes several minutes; the HMI keeps running)")"
    HERMES_REF="$NUEVA" HERMES_COMMIT="$COMMIT" HERMES_ELEGIDA=1 HMI_TAG=prueba deploy/construir.sh app
    descartar() { docker rmi hmi:prueba >/dev/null 2>&1 || true; rm -rf "$PRUEBA"; }
    rechazar() { descartar; docker rmi "hmi-hermes:$NUEVA" >/dev/null 2>&1 || true; falla "$1"; }

    paso "$(L "La pruebo con una copia de tus datos, sin red" "Testing it with a copy of your data, without network")"
    mkdir -p "$RESP"; chmod 700 "$RESP"
    docker exec hmi-app python -m hmi.hermes_check copiar "$PRUEBA" || rechazar "$(L "no pude copiar los datos: seguís con $AHORA" "I couldn't copy the data: you're still on $AHORA")"
    docker run --rm --network none --user "$(id -u):$(id -g)" --memory 3g -v "$PRUEBA:$PRUEBA" \
      -e HMI_HOME="$PRUEBA" -e HMI_HERMES_HOME="$PRUEBA" -e HMI_DATA="$PRUEBA" hmi:prueba python -m hmi.hermes_check probar \
      || rechazar "$(L "Hermes $NUEVA no pasó la prueba: seguís con $AHORA y no se tocó nada" "Hermes $NUEVA didn't pass the test: you're still on $AHORA and nothing was touched")"
    descartar

    seguir "$(L "Pasó la prueba. ¿Cambio ahora? La HMI se corta alrededor de un minuto." "It passed the test. Switch now? The HMI goes down for about a minute.")" || { echo "$(L "Quedó armada: volvé a correr el comando cuando quieras." "It's built: run the command again whenever you want.")"; exit 0; }
    sin_tareas
    paso "$(L "Cambio de versión" "Switching version")"
    anotar "$NUEVA" "$COMMIT"
    poner_imagen || { anotar "$AHORA" "$AHORA_COMMIT"; poner_imagen; falla "$(L "no pude armar la imagen: seguís con $AHORA" "I couldn't build the image: you're still on $AHORA")"; }
    parar
    tar -C "$CASA" --exclude hermes/installs -cf "$COPIA.tmp" hermes || { anotar "$AHORA" "$AHORA_COMMIT"; poner_imagen; subir; falla "$(L "no pude guardar la copia de los datos: seguís con $AHORA" "I couldn't save the copy of the data: you're still on $AHORA")"; }
    chmod 600 "$COPIA.tmp"; mv "$COPIA.tmp" "$COPIA"
    poner_env HERMES_ANTERIOR "$AHORA"; poner_env HERMES_ANTERIOR_COMMIT "$AHORA_COMMIT"
    if subir && sana; then
      limpiar_imagenes >/dev/null
      printf '\n\033[96m✓ %s\033[0m %s\n' "$(L "Hermes quedó en $NUEVA." "Hermes is now on $NUEVA.")" "$(L "Si algo anda mal:" "If anything goes wrong:") ./hmictl volver hermes"
    else
      echo "$(L "No arrancó bien: vuelvo a $AHORA…" "It didn't start properly: going back to $AHORA…")"
      parar; restaurar; anotar "$AHORA" "$AHORA_COMMIT"; poner_env HERMES_ANTERIOR ""; poner_env HERMES_ANTERIOR_COMMIT ""
      poner_imagen && subir && sana || falla "$(L "tampoco arrancó la anterior: mirá ./hmictl logs hermes (tus datos están en $COPIA)" "the previous one didn't start either: check ./hmictl logs hermes (your data is in $COPIA)")"
      falla "$(L "Hermes $NUEVA no arrancó. Quedaste en $AHORA, con tus datos como estaban" "Hermes $NUEVA didn't start. You're on $AHORA, with your data as it was")"
    fi ;;
  volver)
    ANT="$(env_de HERMES_ANTERIOR)"; ANTC="$(env_de HERMES_ANTERIOR_COMMIT)"
    [ -n "$ANT" ] && [ -f "$COPIA" ] || falla "$(L "no hay una versión anterior guardada" "there's no previous version saved")"
    DEL="$(date -r "$COPIA" '+%Y-%m-%d %H:%M')"
    echo "$(L "Vuelvo de Hermes $AHORA a $ANT, con los datos del $DEL." "Going back from Hermes $AHORA to $ANT, with the data from $DEL.")"
    echo "$(L "Se pierden las charlas, la memoria y las tareas posteriores (quedan guardadas en $RESP/hermes-descartado). Tus proyectos no se tocan." "Later chats, memory and tasks are lost (they're kept in $RESP/hermes-descartado). Your projects aren't touched.")"
    seguir "$(L "¿Sigo?" "Continue?")" || exit 0
    sin_tareas
    paso "$(L "Vuelvo a $ANT" "Going back to $ANT")"
    anotar "$ANT" "$ANTC"
    poner_imagen || { anotar "$AHORA" "$AHORA_COMMIT"; poner_imagen; falla "$(L "no pude armar la imagen anterior: seguís con $AHORA" "I couldn't build the previous image: you're still on $AHORA")"; }
    parar; restaurar; poner_env HERMES_ANTERIOR ""; poner_env HERMES_ANTERIOR_COMMIT ""
    subir && sana || falla "$(L "no arrancó: mirá ./hmictl logs hermes" "it didn't start: check ./hmictl logs hermes")"
    limpiar_imagenes >/dev/null
    printf '\n\033[96m✓ %s\033[0m\n' "$(L "Hermes volvió a $ANT." "Hermes is back on $ANT.")" ;;
  *) sed -n 2,4p "$0"; exit 2 ;;
esac
