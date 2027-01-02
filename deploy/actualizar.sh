#!/usr/bin/env bash
# Instala la versión de la HMI que ya está en esta carpeta (./hmictl actualizar la trae con git y llama a esto).
#   1) arma las imágenes nuevas con la HMI andando; 2) la para y guarda un respaldo; 3) instala;
#   4) si no arranca, vuelve sola a las imágenes y los datos de antes.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
DC=(docker compose -f deploy/compose.yaml --env-file deploy/.env)
falla() { MOTIVO="$1"; printf '%s✗ %s%s\n' "$M" "$1" "$O" >&2; exit 1; }
# cada paso dice cuánto tardó el anterior, para que se vea en qué se va el tiempo
tardo() { [ -z "${DESDE:-}" ] || printf '  %s%s%s\n' "$D" "$(duracion $((SECONDS - DESDE)))" "$O"; DESDE=$SECONDS; }
paso()  { tardo; avanza "${@:2}"; printf '\n%s▸ %s%s\n' "$C" "$1" "$O"; estado_app actualizando "$1"; }
IMAGEN="$(env_de HMI_IMAGE)"; ETAPA=nada; MOTIVO=""; RESPALDO_HECHO=""
NOTA="$(mktemp)"

imagenes_de_antes() {
  if docker image inspect hmi:anterior >/dev/null 2>&1; then docker tag hmi:anterior "$IMAGEN"; docker tag hmi:anterior hmi:latest; fi
  if docker image inspect hmi-sandbox:anterior >/dev/null 2>&1; then docker tag hmi-sandbox:anterior hmi-sandbox:1; fi
}
al_salir() {
  local c=$?; trap - EXIT; rm -f "$NOTA"
  [ "$ETAPA" != lista ] || return 0
  set +e
  [ "$ETAPA" = nada ] || imagenes_de_antes
  if [ "$ETAPA" = cambiando ]; then
    printf '\n%s! %s%s\n' "$G" "$(L "La versión nueva no arrancó: vuelvo a la de antes" "The new version didn't start: going back to the previous one")" "$O"
    estado_app actualizando "$(L "No arrancó: vuelvo a la versión de antes" "It didn't start: going back to the previous version")"
    if HMI_SI=1 HMI_VOLVER_IMAGEN="$IMAGEN" deploy/respaldo.sh restaurar "$RESPALDO_HECHO"; then
      estado_app fallo "$(L "La versión nueva no arrancó. Volviste a la de antes, con tus datos." "The new version didn't start. You're back on the previous one, with your data.")"
    else
      estado_app fallo "$(L "La versión nueva no arrancó y no pude volver sola. Respaldo: $RESPALDO_HECHO" "The new version didn't start and I couldn't go back by myself. Backup: $RESPALDO_HECHO")"
    fi
  else
    [ "$ETAPA" = nada ] || "${DC[@]}" up -d >/dev/null 2>&1
    estado_app fallo "${MOTIVO:-$(L "No se pudo actualizar. Seguís con la versión de antes." "The update failed. You're still on the previous version.")}"
  fi
  exit "$([ "$c" = 0 ] && echo 1 || echo "$c")"
}
trap al_salir EXIT

[ -n "$IMAGEN" ] || falla "$(L "la HMI no está instalada: corré ./instalar" "HMI isn't installed: run ./install")"
sin_tareas
paso "$(L "Preparo la versión nueva (la HMI sigue andando)" "Preparing the new version (HMI keeps running)")" 3 65 60
if docker image inspect "$IMAGEN" >/dev/null 2>&1; then docker tag "$IMAGEN" hmi:anterior; fi
if docker image inspect hmi-sandbox:1 >/dev/null 2>&1; then docker tag hmi-sandbox:1 hmi-sandbox:anterior; fi
ETAPA=imagenes
deploy/construir.sh todo || falla "$(L "no se pudo construir la versión nueva. Seguís con la de antes." "the new version couldn't be built. You're still on the previous one.")"
sin_tareas

paso "$(L "Guardo un respaldo" "Saving a backup")" 65 75 10
HMI_DEJAR_PARADA=1 HMI_NOMBRE_EN="$NOTA" deploy/respaldo.sh crear -auto || falla "$(L "sin respaldo no actualizo. Seguís con la versión de antes." "no backup, no update. You're still on the previous version.")"
RESPALDO_HECHO="$(cat "$NOTA")"

paso "$(L "Instalo la versión nueva" "Installing the new version")" 75 90 20
ETAPA=cambiando
if [ -t 0 ] && [ -t 1 ]; then ./instalar; else ./instalar --si </dev/null; fi
sana || falla "$(L "la versión nueva no responde" "the new version isn't responding")"
ETAPA=lista; tardo
limpiar_imagenes >/dev/null 2>&1 || true          # las que quedaron sin nombre; la de antes sigue, por si hay que volver
if [ -f casa/.env ]; then        # lo publicado sigue andando mientras tanto; si no se puede, no es motivo para volver atrás
  paso "$(L "Actualizo Infra" "Updating Infra")" 90 99 20
  deploy/casa.sh actualizar || printf '%s!%s %s\n' "$G" "$O" "$(L "no se pudo: probá con ./hmictl infra actualizar" "it didn't work: try ./hmictl infra update")"
fi
deploy/modelo.sh renovar || true            # si esta máquina tiene su modelo: lo ya bajado queda
estado_app listo "$(L "HMI actualizada." "HMI updated.")"
printf '%s✓%s %s\n' "$C" "$O" "$(L "Actualizada en $(duracion $SECONDS)." "Updated in $(duracion $SECONDS).")"
printf '  %s\n' "$(L "Respaldo de antes de actualizar: $RESPALDO_HECHO (./hmictl respaldos)" "Backup from before the update: $RESPALDO_HECHO (./hmictl backups)")"
