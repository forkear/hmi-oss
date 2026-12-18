#!/bin/sh
# Instala (como root) el servicio que aplica sandbox/host-firewall.sh en cada arranque y lo aplica ya.
set -e
[ "$(id -u)" = 0 ] || { echo "Correlo con sudo." >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
install -m 755 "$HERE/host-firewall.sh" /usr/local/sbin/hmi-sandbox-firewall
cat > /etc/systemd/system/hmi-sandbox-firewall.service <<UNIT
[Unit]
Description=el agente principal: los contenedores del equipo no pueden conectarse a esta máquina
After=network-pre.target docker.service
Wants=network-pre.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/hmi-sandbox-firewall
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now hmi-sandbox-firewall.service
/usr/local/sbin/hmi-sandbox-firewall
