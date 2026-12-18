#!/bin/sh
# Cierra esta máquina para los contenedores del equipo (su red; por defecto 172.31.250.0/24): desde ahí se veían el SSH y el
# nginx de la HMI por la IP del puente. Las conexiones que abre la máquina hacia ellos (vista previa) siguen
# andando (son respuestas de conexiones ya establecidas). Necesita root: `sudo sandbox/host-firewall.sh`.
# `sandbox/setup.sh` instala un servicio (hmi-sandbox-firewall) que lo vuelve a aplicar al arrancar.
set -e
NET="${1:-${HMI_SANDBOX_SUBNET:-172.31.250.0/24}}"
case "$NET" in *[!0-9./]*|'') echo "red inválida: $NET" >&2; exit 2 ;; esac
iptables -C INPUT -s "$NET" -m conntrack --ctstate NEW -j DROP 2>/dev/null \
  || iptables -I INPUT 1 -s "$NET" -m conntrack --ctstate NEW -j DROP
echo "listo: los contenedores del equipo ya no pueden abrir conexiones hacia esta máquina"
