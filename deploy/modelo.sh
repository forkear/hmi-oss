#!/usr/bin/env bash
# Un modelo de IA en esta misma máquina, si tiene una placa de video que alcance. Opcional: HMI también usa el que ya tengas en otra.
#   ./hmictl modelo instalar   elige el que le entra a la placa, lo baja (unos 30 GB) y lo deja andando
#   ./hmictl modelo estado | logs | parar | arrancar | quitar
# Son dos contenedores en la red de HMI, sin puertos abiertos: el que baja y vigila (hmi/model_fetch.py) y el servidor (llama.cpp).
# Todo vive en HMI_HOME/modelo. Una descarga cortada sigue sola, también después de un corte de luz.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
falla() { printf '%s✗ %s%s\n' "$M" "$1" "$O" >&2; exit 1; }
ok()    { printf '   %s✓%s %s\n' "$C" "$O" "$1"; }
CASA="$(env_de HMI_HOME)"; IMAGEN="$(env_de HMI_IMAGE)"; SYS="${HMI_SYS:-/sys}"
[ -n "$CASA" ] && [ -n "$IMAGEN" ] || falla "$(L "la HMI no está instalada: corré ./instalar" "HMI isn't installed: run ./install")"
D="$CASA/modelo"; SERVIDOR=hmi-modelo; BAJA=hmi-modelo-baja; RED="${HMI_MODELO_RED:-hmi-egress}"
LLAMA="ghcr.io/ggml-org/llama.cpp"; VER="$(version_de LLAMACPP)"
mkdir -p "$D/registro"

escribir() { local t; t="$(mktemp "$D/.$1.XXXXXX")"; cat > "$t"; chmod 644 "$t"; mv -f "$t" "$D/$1"; }
anotar()   { printf 'situacion=%s\ncuando=%s\nmensaje=%s\nmodelo=%s\ntotal=%s\n' "$1" "$(date +%s)" "${2:-}" "${MODELO:-}" "${TOTAL:-0}" | escribir estado; }
puesto()   { docker inspect "$BAJA" >/dev/null 2>&1; }

# Qué placa hay, en MARCA (nvidia | amd | ""), PLACA, MEMORIA (MB) y SIRVE (1 = lista para usar)
placa() {
  local d v vram l
  MARCA="" PLACA="" MEMORIA=0 SIRVE=0
  if l="$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits 2>/dev/null)" && [ -n "$l" ]; then
    MARCA=nvidia; PLACA="$(printf '%s\n' "$l" | head -1 | cut -d, -f1)"; MEMORIA="$(printf '%s\n' "$l" | awk -F, '{n+=$2} END{print int(n)}')"
    ! docker info --format '{{json .Runtimes}}{{json .DiscoveredDevices}}' 2>/dev/null | grep -q nvidia || SIRVE=1
    return 0
  fi
  for d in "$SYS"/bus/pci/devices/*; do
    case "$(cat "$d/class" 2>/dev/null)" in 0x0300*|0x0302*) ;; *) continue ;; esac
    v="$(cat "$d/vendor" 2>/dev/null)"
    # el controlador libre de NVIDIA anda con las RTX y las GTX 16 en adelante (0x1e00…)
    if [ "$v" = 0x10de ] && [ $(($(cat "$d/device"))) -ge $((0x1e00)) ]; then MARCA=nvidia; PLACA=NVIDIA; return 0; fi
    vram="$(cat "$d/mem_info_vram_total" 2>/dev/null || echo 0)"
    if [ "$v" = 0x1002 ] && [ $((vram / 1048576)) -gt "$MEMORIA" ] && [ "$vram" -gt 7500000000 ]; then
      MARCA=amd; PLACA="AMD Radeon"; MEMORIA=$((vram / 1048576)); SIRVE=1
    fi
  done
}
elegido() {     # uno que se eligió en la app espera en pedido.json: no se elige otro
  [ -f "$D/pedido.json" ] || return 1
  MODELO="$(sed -n 's/^ "model": "\([^"]*\)".*/\1/p' "$D/pedido.json" | head -1)" TOTAL=0
}
elegir() {      # deja MODELO, VERSION_M y TOTAL; falso si no hay uno para esta placa
  local ram r extra=()
  ram="$(awk '/^MemTotal/{print int($2/1024)}' /proc/meminfo)"
  [ -z "${HMI_MODELO_PLAN:-}" ] || extra=(-e HMI_MODELO_PLAN=/plan.json -v "$HMI_MODELO_PLAN:/plan.json:ro")
  r="$(docker run --rm --network none --user "$(id -u):$(id -g)" "${extra[@]}" -v "$D:/modelo" --entrypoint python -w /opt/hmi "$IMAGEN" -m hmi.model_fetch elegir "$MEMORIA" "$ram")" || return 1
  read -r MODELO VERSION_M TOTAL <<< "$r"
}
mirar() {       # qué podría hacer esta máquina (lo muestra la app). Si ya está puesto, no toca nada
  ! puesto || return 0
  placa; MODELO="" TOTAL=0
  printf 'placa=%s\nmemoria=%s\n' "$PLACA" "$MEMORIA" | escribir placa
  if [ -z "$MARCA" ]; then anotar no
  elif [ "$SIRVE" = 0 ]; then anotar falta
  elif elegir; then anotar disponible
  else anotar no; fi
}
# El servidor: arranca con lo que diga `args` y, cuando cambia `vuelta`, de nuevo con lo que diga ahora. Lo primero que dice queda en
# registro/arranque, y la vuelta en la que se cayó, en registro/salio: con eso model_fetch.py sabe si volver al modelo anterior.
# shellcheck disable=SC2016
SERVIR='P=; trap "[ -z \"\$P\" ] || kill \$P; exit 0" TERM INT
while :; do
  until [ -f /modelo/completo ] && [ -f /modelo/vuelta ]; do sleep 2; done
  V="$(cat /modelo/vuelta)"; mapfile -t A < /modelo/args; rm -f /registro/salio
  /app/llama-server "${A[@]}" > >(tee -p >(head -c 300000 > /registro/arranque)) 2>&1 & P=$!
  while kill -0 $P 2>/dev/null && [ "$(cat /modelo/vuelta)" = "$V" ]; do sleep 1; done
  if [ "$(cat /modelo/vuelta)" = "$V" ]; then sleep 1; echo "$V" > /registro/salio; for i in 1 2 3 4 5 6 7 8 9 10; do [ "$(cat /modelo/vuelta)" = "$V" ] || break; sleep 1; done
  else kill $P 2>/dev/null; for i in $(seq 20); do kill -0 $P 2>/dev/null || break; sleep 1; done; kill -9 $P 2>/dev/null; fi
  wait $P 2>/dev/null; P=
done'
imagen() {      # deja en IMG el programa que va con esta placa, ya bajado
  placa
  case "$MARCA" in
    nvidia) IMG="$LLAMA:server-cuda12-$VER"
      [ "$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1 | cut -d. -f1)" -lt 580 ] || IMG="$LLAMA:server-cuda13-$VER" ;;
    amd) IMG="$LLAMA:server-vulkan-$VER" ;;
    *) IMG="$LLAMA:server-$VER" ;;
  esac
  IMG="${HMI_MODELO_IMAGEN:-$IMG}"
  docker image inspect "$IMG" >/dev/null 2>&1 || docker pull -q "$IMG" >/dev/null
}
levantar() {
  local gpu=() g
  imagen || { anotar fallo "$(L "No pude bajar el servidor de modelos." "I couldn't download the model server.")"; exit 1; }
  case "$MARCA" in
    nvidia) gpu=(--gpus all) ;;
    amd) gpu=(--device /dev/dri); for g in $(stat -c %g /dev/dri/render* /dev/dri/card* 2>/dev/null | sort -u); do gpu+=(--group-add "$g"); done ;;
  esac
  docker rm -f "$SERVIDOR" "$BAJA" >/dev/null 2>&1 || true
  local comun=(-d --restart unless-stopped --network "$RED" --cap-drop ALL --security-opt no-new-privileges --user "$(id -u):$(id -g)"
               --label hmi.modelo=1 --log-opt max-size=10m --log-opt max-file=3)
  docker run "${comun[@]}" --name "$BAJA" --memory 256m -v "$D:/modelo" --entrypoint python -w /opt/hmi "$IMAGEN" -m hmi.model_fetch bajar >/dev/null
  # shellcheck disable=SC2016
  docker run "${comun[@]}" --name "$SERVIDOR" --network-alias modelo "${gpu[@]}" -e HOME=/tmp -v "$D:/modelo:ro" -v "$D/registro:/registro" --entrypoint /bin/bash "$IMG" -c "$SERVIR" >/dev/null
}

case "${1:-estado}" in
  mirar) mirar ;;
  instalar|install)
    placa
    [ -n "$MARCA" ] || [ -n "${HMI_MODELO_PLAN:-}" ] || falla "$(L "no encontré una placa de video que alcance. HMI puede usar un modelo de otra máquina: Más → Servidores" "I didn't find a graphics card that's big enough. HMI can use a model on another machine: More → Servers")"
    if [ "$SIRVE" = 0 ] && [ -z "${HMI_MODELO_PLAN:-}" ]; then
      mirar; falla "$(L "falta el controlador de la placa: sudo deploy/instalar-placa.sh" "the graphics card's driver is missing: sudo deploy/instalar-placa.sh")"
    fi
    printf 'placa=%s\nmemoria=%s\n' "$PLACA" "$MEMORIA" | escribir placa
    elegido || elegir || { anotar no; falla "$(L "la placa tiene $((MEMORIA / 1024)) GB y no alcanza para un modelo que trabaje bien. HMI puede usar uno de otra máquina: Más → Servidores" "the graphics card has $((MEMORIA / 1024)) GB, not enough for a model that works well. HMI can use one on another machine: More → Servers")"; }
    if puesto; then touch "$D/reintentar"; fi
    anotar preparando; levantar
    ok "$(L "$MODELO: se está bajando. Podés seguir usando la máquina: al terminar, HMI lo usa sola" "$MODELO: downloading. You can keep using the machine: when it finishes, HMI uses it by itself")"
    echo "     ./hmictl $(L "modelo estado" "model status")" ;;
  traer) mirar; ! grep -q '^situacion=disponible' "$D/estado" || imagen || true ;;      # el instalador: que esté todo listo para cuando se elija en la app
  renovar) ! puesto || levantar ;;                     # al actualizar HMI: los mismos archivos, con los programas nuevos
  estado|status)
    if ! puesto; then placa; echo "$(L "no hay un modelo en esta máquina" "there's no model on this machine")${PLACA:+ ($PLACA, $((MEMORIA / 1024)) GB)}"; exit 0; fi
    sed -n 's/^\(situacion\|modelo\|version\|mensaje\)=\(.\)/\1: \2/p' "$D/estado"
    awk -F= '/^hecho=/{h=$2} /^total=/{t=$2} END{if (t) printf "%.1f / %.1f GB (%d%%)\n", h/1e9, t/1e9, h*100/t}' "$D/estado" ;;
  logs)     docker logs --tail 100 -f "$SERVIDOR" ;;
  parar|stop)     docker stop "$SERVIDOR" "$BAJA" >/dev/null ;;
  arrancar|start) docker start "$BAJA" "$SERVIDOR" >/dev/null ;;
  quitar|remove)
    puesto || falla "$(L "no hay un modelo en esta máquina" "there's no model on this machine")"
    if [ "${HMI_SI:-}" != 1 ]; then
      read -r -p "$(L "Borro el modelo y lo que se bajó ($(du -sh "$D" | cut -f1)). ¿Sigo? [s/N] " "This deletes the model and its download ($(du -sh "$D" | cut -f1)). Continue? [y/N] ")" r </dev/tty
      case "$r" in s|S|si|y|Y|yes) ;; *) exit 1 ;; esac
    fi
    docker rm -f "$SERVIDOR" "$BAJA" >/dev/null 2>&1 || true
    rm -rf "${D:?}"; mkdir -p "$D/registro"; mirar; ok "$(L "borrado" "deleted")" ;;
  *) echo "./hmictl modelo instalar | estado | logs | parar | arrancar | quitar" >&2; exit 2 ;;
esac
