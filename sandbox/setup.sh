#!/usr/bin/env bash
# Prepara el entorno aislado del equipo (ver hmi/sandbox.py y memorias/arquitectura.md, "Sandbox").
# Se puede correr de nuevo cuando quieras (por ejemplo, después de cambiar el servidor del modelo).
#
#   sandbox/setup.sh            imágenes, red, proxy y servicio del equipo
#   sandbox/setup.sh --aislar   además pasa la terminal de los subagentes al entorno aislado
#                               (después hay que reiniciar Hermes: systemctl --user restart hermes-gateway)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
HMI="$(dirname "$HERE")"
PY="$HMI/.venv/bin/python"
cd "$HERE"

command -v docker >/dev/null || { echo "Falta Docker." >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "No puedo usar Docker: ¿tu usuario está en el grupo docker?" >&2; exit 1; }

echo "== servidores de modelos que el proxy deja pasar"
MODEL_HOSTS="$(cd "$HMI" && "$PY" -m hmi.sandbox_setup)"
echo "   ${MODEL_HOSTS:-(ninguno en la red local)}"
umask 077
printf 'MODEL_HOSTS=%s\n' "$MODEL_HOSTS" > "$HERE/.env"      # lo lee docker compose

echo "== imagen de trabajo (hmi-sandbox:1)"
docker build -q -t hmi-sandbox:1 \
  --build-arg HOST_HOME="$HOME" --build-arg HOST_UID="$(id -u)" --build-arg HOST_GID="$(id -g)" \
  --build-arg HMI_DIR="$HMI" "$HERE" >/dev/null

echo "== red interna y proxy de salida"
docker compose -f "$HERE/compose.yaml" up -d --build proxy

mkdir -p "$HOME/.local/share/hmi-sandbox/run" "$HOME/.local/share/hmi-sandbox/opencode"

echo "== servicio del equipo (hmi-equipo)"
mkdir -p "$HOME/.config/systemd/user"
sed "s|%h/codigos/hmi|$HMI|g" "$HMI/scripts/hmi-equipo.service" > "$HOME/.config/systemd/user/hmi-equipo.service"
systemctl --user daemon-reload
systemctl --user enable --now hmi-equipo.service
systemctl --user restart hmi-equipo.service

if [ "${1:-}" = "--aislar" ]; then
  echo "== subagentes al entorno aislado"
  (cd "$HMI" && "$PY" -m hmi.sandbox_setup --aislar)
  echo "   Reiniciá Hermes para que lo tome: systemctl --user restart hermes-gateway"
fi

if ! sudo -n iptables -C INPUT -s 172.31.250.0/24 -m conntrack --ctstate NEW -j DROP 2>/dev/null; then
  echo
  echo "Falta un paso con permisos de administrador (cierra esta máquina para los contenedores):"
  echo "  sudo $HERE/install-firewall.sh"
fi
echo "Listo."
