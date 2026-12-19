#!/bin/sh
# Instala (como root) el servicio que aplica sandbox/host-firewall.sh en cada arranque y lo aplica ya.
set -e
[ "$(id -u)" = 0 ] || { echo "Correlo con sudo." >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
NET="${1:-172.31.250.0/24}"            # la red de los contenedores de trabajo (HMI_SANDBOX_SUBNET)
case "$NET" in *[!0-9./]*|'') echo "red inválida: $NET" >&2; exit 2 ;; esac
install -m 755 "$HERE/host-firewall.sh" /usr/local/sbin/hmi-sandbox-firewall
# un servicio por red: si en la máquina hay más de una HMI (cada una con su red), ninguna pisa la regla de otra
if [ "$NET" = "172.31.250.0/24" ]; then UNIT=hmi-sandbox-firewall
else UNIT="hmi-sandbox-firewall-$(printf '%s' "$NET" | tr './' '--')"; fi
cat > "/etc/systemd/system/$UNIT.service" <<UNIT
[Unit]
Description=HMI: los contenedores del equipo ($NET) no pueden conectarse a esta máquina
After=network-pre.target docker.service
Wants=network-pre.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/hmi-sandbox-firewall $NET
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now "$UNIT.service"
/usr/local/sbin/hmi-sandbox-firewall "$NET"
