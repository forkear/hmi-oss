#!/usr/bin/env bash
# Lo corre el servicio hmi-actualizador de esta máquina (deploy/instalar-actualizador.sh), con tu usuario:
#   - una vez por día, para saber si hay una versión nueva;
#   - cuando la app deja un pedido en HMI_HOME/actualizador/pedido.
#
# La app no maneja Docker ni esta máquina: lo único que puede pedir es una de estas palabras: «mirar»,
# «actualizar», «hermes» (la última publicada), «hermes-volver» (la que tenías), «syndicoder» y «syndicoder-volver» (lo mismo), «modelo» (bajar uno para la placa de esta máquina) o «copia», «copia-lugares», «copia-ver» y «copia-recuperar» (deploy/copias.sh). No elige qué versión, de dónde ni qué comando: sale siempre del git de esta carpeta, del de Hermes y del de Syndicoder.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
CASA="$(env_de HMI_HOME)"; D="$CASA/actualizador"
[ -n "$CASA" ] && [ -d "$CASA/data" ] || exit 0
[ ! -L "$D" ] && mkdir -p "$D" && [ -d "$D" ] || exit 1
exec 9>deploy/.env.actualizador; flock -n 9 || exit 0          # de a uno
export GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=15" HMI_ACTUALIZADOR=1 HMI_SI=1

QUE=mirar
if [ -f "$D/pedido" ] && [ ! -L "$D/pedido" ]; then QUE="$(head -c 32 "$D/pedido" | tr -d '\000')"; fi
rm -rf "$D/pedido"
case "$QUE" in mirar|actualizar|hermes|hermes-volver|syndicoder|syndicoder-volver|modelo|copia|copia-lugares|copia-ver|copia-recuperar) ;; *) exit 0 ;; esac

mirar() {       # deja en SITUACION, MENSAJE y CAMBIOS qué hay de nuevo
  local puesta destino
  CAMBIOS=""; MENSAJE=""
  if ! timeout 60 git fetch --quiet 2>/dev/null; then
    SITUACION=sin_datos; MENSAJE="$(L "No pude consultar GitHub desde esta máquina (¿hay internet y acceso al repositorio?)" "I couldn't check GitHub from this machine (is there internet and access to the repository?)")"; return 0
  fi
  if ! git rev-parse -q --verify '@{u}' >/dev/null 2>&1; then
    SITUACION=sin_datos; MENSAJE="$(L "La rama de esta carpeta no sigue a ninguna de GitHub" "This folder's branch doesn't track one on GitHub")"; return 0
  fi
  puesta="$(env_de HMI_COMMIT)"; git cat-file -e "$puesta^{commit}" 2>/dev/null || puesta="$(git rev-parse HEAD)"
  destino='@{u}'; [ "$(git rev-list --count 'HEAD..@{u}')" -gt 0 ] || destino=HEAD
  CAMBIOS="$(git log --no-merges --format=%s "$puesta..$destino")"
  if [ -n "$CAMBIOS" ]; then SITUACION=hay; else SITUACION=al_dia; fi
}

case "$QUE" in copia) exec deploy/copias.sh hacer ;; copia-*) exec deploy/copias.sh "${QUE#copia-}" ;; esac
if [ "$QUE" = modelo ]; then exec deploy/modelo.sh instalar; fi          # solo lo deja bajando: sigue en su contenedor
if [ "$QUE" = mirar ]; then deploy/respaldo.sh anotar || true; deploy/modelo.sh mirar || true; mirar; estado_app "$SITUACION" "$MENSAJE"; exit 0; fi

# Después se anota de nuevo qué hay, porque cambió a qué Hermes se puede volver
case "$QUE" in hermes|hermes-volver)
  BIEN=0; if [ "$QUE" = hermes ]; then deploy/hermes.sh actualizar || BIEN=$?; else deploy/hermes.sh volver || BIEN=$?; fi
  mirar; estado_app "$SITUACION" "$MENSAJE"; exit "$BIEN" ;;
syndicoder|syndicoder-volver)
  BIEN=0; if [ "$QUE" = syndicoder ]; then deploy/syndicoder.sh actualizar || BIEN=$?; else deploy/syndicoder.sh volver || BIEN=$?; fi
  mirar; estado_app "$SITUACION" "$MENSAJE"; exit "$BIEN" ;;
esac

estado_app actualizando "$(L "Busco la versión nueva" "Looking for the new version")"
if ! SALIDA="$(timeout 120 git pull --ff-only 2>&1)"; then
  estado_app fallo "$(L "No pude traer la versión nueva; no se tocó nada" "I couldn't get the new version; nothing was touched"): $(printf '%s' "$SALIDA" | tail -1)"; exit 1
fi
exec 9>&-                               # lo que sigue es de la versión recién traída
exec deploy/actualizar.sh
