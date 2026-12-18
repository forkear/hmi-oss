#!/bin/sh
# Cierra esta máquina para los contenedores del equipo (red 172.31.250.0/24): desde ahí se veían el SSH y el
# nginx de la HMI por la IP del puente. Las conexiones que abre la máquina hacia ellos (vista previa) siguen
# andando (son respuestas de conexiones ya establecidas). Necesita root: `sudo sandbox/host-firewall.sh`.
# `sandbox/setup.sh` instala un servicio (hmi-sandbox-firewall) que lo vuelve a aplicar al arrancar.
set -e
NET=172.31.250.0/24
iptables -C INPUT -s "$NET" -m conntrack --ctstate NEW -j DROP 2>/dev/null \
  || iptables -I INPUT 1 -s "$NET" -m conntrack --ctstate NEW -j DROP
echo "listo: los contenedores del equipo ya no pueden abrir conexiones hacia esta máquina"
