#!/usr/bin/env bash
# Instala (como root) el servicio que deja actualizar la HMI desde la app:  sudo deploy/instalar-actualizador.sh USUARIO
#   --revisar   dice si ya está puesto y al día (sin root)        --quitar   lo saca
# Corre con el usuario dueño de esta carpeta, nunca como root. Ver deploy/actualizador.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
AQUI="$PWD"; CASA="$(env_de HMI_HOME)"; U=hmi-actualizador; EN=/etc/systemd/system
unidades() {      # imprime cada archivo; $1 = usuario
  case "$2" in
    service) cat <<UNIT
[Unit]
Description=HMI: buscar o instalar la versión nueva
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=oneshot
User=$1
WorkingDirectory=$AQUI
ExecStart=/usr/bin/env bash "$AQUI/deploy/actualizador.sh"
NoNewPrivileges=yes
TimeoutStartSec=5400
UNIT
      ;;
    path) cat <<UNIT
[Unit]
Description=HMI: la app pidió buscar o instalar una versión

[Path]
PathExists=$CASA/actualizador/pedido
Unit=$U.service

[Install]
WantedBy=multi-user.target
UNIT
      ;;
    timer) cat <<UNIT
[Unit]
Description=HMI: buscar versiones una vez por día

[Timer]
OnBootSec=10min
OnUnitActiveSec=1d
RandomizedDelaySec=1h

[Install]
WantedBy=timers.target
UNIT
      ;;
  esac
}
DUENO="$(stat -c %U .)"
case "${1:-}" in
  --revisar)
    for k in service path timer; do unidades "$DUENO" $k | cmp -s - "$EN/$U.$k" || exit 1; done
    systemctl is-active --quiet "$U.path" ;;
  --quitar)
    systemctl disable --now "$U.path" "$U.timer" 2>/dev/null || true
    rm -f "$EN/$U.service" "$EN/$U.path" "$EN/$U.timer"; systemctl daemon-reload ;;
  *)
    [ "$(id -u)" = 0 ] || { echo "$(L "Correlo con sudo." "Run it with sudo.")" >&2; exit 1; }
    QUIEN="${1:-$DUENO}"
    [ "$QUIEN" = "$DUENO" ] && [ "$QUIEN" != root ] || { echo "$(L "tiene que ser el dueño de esta carpeta ($DUENO), y no root" "it has to be this folder's owner ($DUENO), and not root")" >&2; exit 1; }
    case "$AQUI$CASA" in *[\"%\\]*|*$'\n'*) echo "$(L "la ruta tiene caracteres que systemd no acepta" "the path has characters systemd doesn't accept")" >&2; exit 1 ;; esac
    case "$CASA" in /*) ;; *) echo "HMI_HOME?" >&2; exit 1 ;; esac
    for k in service path timer; do unidades "$QUIEN" $k > "$EN/$U.$k"; done
    systemctl daemon-reload; systemctl enable --now "$U.path" "$U.timer"; systemctl start --no-block "$U.service" ;;
esac
