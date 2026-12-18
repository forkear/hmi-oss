#!/usr/bin/env bash
# Una sola vez, como administrador: suma a nginx las direcciones p-<proyecto>.miservidor.lan.
#   sudo ~/codigos/hmi/deploy/instalar-vista-previa.sh
set -euo pipefail
SRC="$(dirname "$(readlink -f "$0")")/nginx-vista-previa.conf"
install -m 644 "$SRC" /etc/nginx/sites-available/vista-previa.conf
ln -sf ../sites-available/vista-previa.conf /etc/nginx/sites-enabled/vista-previa.conf
nginx -t
systemctl reload nginx
echo "Listo: https://p-<proyecto>.miservidor.lan ya pasa por nginx."
