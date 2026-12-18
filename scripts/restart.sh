#!/usr/bin/env bash
# Reinicio seguro de la HMI en producción (esta máquina).
#   1. verifica el código (pyflakes + tests + import)  → si algo falla, NO reinicia
#   2. avisa si hay dispositivos conectados (el reinicio corta sus sesiones)
#   3. reinicia el servicio, espera que levante y muestra salud + últimos logs
# Uso: scripts/restart.sh [-y]   (-y: no preguntar aunque haya dispositivos conectados)
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
SERVICE=hmi
PORT=${HMI_PORT:-8200}

echo "▸ verificando código…"
$PY -m pyflakes hmi server.py tests
$PY -m pytest -q
$PY -c "import hmi.app" >/dev/null

conns=$(ss -Htn state established "( sport = :$PORT )" | wc -l)
if [[ $conns -gt 0 && ${1:-} != "-y" ]]; then
  read -r -p "Hay $conns conexión(es) abiertas a la HMI; el reinicio las corta. ¿Seguir? [s/N] " ans
  [[ $ans == [sS]* ]] || { echo "cancelado"; exit 1; }
fi

echo "▸ reiniciando $SERVICE…"
since=$(date '+%Y-%m-%d %H:%M:%S')
systemctl --user restart "$SERVICE"
for _ in $(seq 30); do
  if curl -sk -m 2 -o /dev/null "https://127.0.0.1:$PORT/api/me" || curl -s -m 2 -o /dev/null "http://127.0.0.1:$PORT/api/me"; then break; fi
  sleep 0.5
done
systemctl --user is-active --quiet "$SERVICE" || { echo "✗ el servicio no quedó activo"; journalctl --user -u "$SERVICE" --since "$since" --no-pager | tail -30; exit 1; }
echo "▸ salud: $(curl -sk -m 8 "https://127.0.0.1:$PORT/api/health" 2>/dev/null || curl -s -m 8 "http://127.0.0.1:$PORT/api/health")"
journalctl --user -u "$SERVICE" --since "$since" --no-pager | tail -8
echo "✓ listo"
