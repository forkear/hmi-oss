#!/usr/bin/env bash
# Instala (como root) el servicio que cuida esta máquina:  sudo deploy/instalar-servidor.sh
#   --revisar   dice si ya está puesto y al día (sin root)        --quitar   lo saca
# HMI y la casa solo pueden pedirle cuatro cosas. Ver deploy/servidor.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
REPO="$PWD"; U=hmi-servidor; EN=/etc/systemd/system; PUESTO=/usr/local/lib/hmi/servidor.sh
DUENO="$(stat -c %U .)"
[ -n "$IDIOMA" ] || IDIOMA="$(sed -n 's/^HMI_LANG=//p' casa/.env 2>/dev/null | tail -1)"
CARPETAS=()
for c in "$(env_de HMI_HOME)" "$(sed -n 's/^CASA_HOME=//p' casa/.env 2>/dev/null | tail -1)"; do [ -z "$c" ] || CARPETAS+=("$c"); done
conf() { printf 'DUENO=%q\nREPO=%q\nIDIOMA=%q\nCARPETAS=(' "$DUENO" "$REPO" "${IDIOMA:-es}"; printf ' %q' "${CARPETAS[@]}"; printf ' )\n'; }
unidad() {
  case "$1" in
    service) printf '[Unit]\nDescription=HMI: cuidar esta máquina (actualizaciones y reinicio)\nAfter=network-online.target docker.service\nWants=network-online.target\n\n[Service]\nType=oneshot\nExecStart=/bin/bash %s\nTimeoutStartSec=7200\n' "$PUESTO" ;;
    path) printf '[Unit]\nDescription=HMI: un pedido para esta máquina\n\n[Path]\n'; printf 'PathExists=%s/servidor/pedido\n' "${CARPETAS[@]}"; printf 'Unit=%s.service\n\n[Install]\nWantedBy=multi-user.target\n' "$U" ;;
    timer) printf '[Unit]\nDescription=HMI: ver cómo está esta máquina\n\n[Timer]\nOnBootSec=1min\nOnUnitActiveSec=6h\nRandomizedDelaySec=2min\n\n[Install]\nWantedBy=timers.target\n' ;;
  esac
}
case "${1:-}" in
  --revisar)
    [ "${#CARPETAS[@]}" -gt 0 ] || exit 1
    cmp -s deploy/servidor.sh "$PUESTO" && conf | cmp -s - /etc/hmi-servidor.conf || exit 1
    for k in service path timer; do unidad $k | cmp -s - "$EN/$U.$k" || exit 1; done
    systemctl is-active --quiet "$U.path" ;;
  --quitar)
    systemctl disable --now "$U.path" "$U.timer" 2>/dev/null || true
    rm -f "$EN/$U.service" "$EN/$U.path" "$EN/$U.timer" "$PUESTO" /etc/hmi-servidor.conf; systemctl daemon-reload ;;
  "")
    [ "$(id -u)" = 0 ] || { echo "$(L "Correlo con sudo." "Run it with sudo.")" >&2; exit 1; }
    [ "${#CARPETAS[@]}" -gt 0 ] || { echo "$(L "acá no está instalada HMI ni la casa de las aplicaciones" "neither HMI nor the applications' home is installed here")" >&2; exit 1; }
    [ "$DUENO" != root ] || { echo "$(L "la carpeta de HMI tiene que ser de un usuario, no de root" "HMI's folder has to belong to a user, not to root")" >&2; exit 1; }
    for c in "$REPO" "${CARPETAS[@]}"; do case "$c" in /*) ;; *) echo "$c?" >&2; exit 1 ;; esac
      case "$c" in *[\"%\\\ ]*|*$'\n'*) echo "$(L "la ruta tiene caracteres que systemd no acepta" "the path has characters systemd doesn't accept")" >&2; exit 1 ;; esac; done
    install -d -m 755 /usr/local/lib/hmi
    install -o root -g root -m 755 deploy/servidor.sh "$PUESTO"
    conf > /etc/hmi-servidor.conf; chmod 644 /etc/hmi-servidor.conf
    for k in service path timer; do unidad $k > "$EN/$U.$k"; done
    systemctl daemon-reload; systemctl enable --now "$U.path" "$U.timer"; systemctl start --no-block "$U.service"
    echo "$(L "Listo: HMI ya puede mostrar y actualizar esta máquina." "Done: HMI can now show and update this machine.")" ;;
  *) echo "sudo deploy/instalar-servidor.sh [--revisar | --quitar]" >&2; exit 2 ;;
esac
