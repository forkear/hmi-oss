#!/usr/bin/env bash
# Pone la HMI detrás de nginx con tu dominio y tu certificado. Una vez, como administrador:
#   sudo deploy/instalar-nginx.sh --dominio hmi.casa.lan --cert /ruta/cert.crt --key /ruta/cert.key \
#        [--vistas casa.lan --prefijo hp-]
# Después: ./hmictl arrancar (toma de deploy/.env HMI_BIND=127.0.0.1, HMI_TLS=0, HMI_BEHIND_PROXY=1 y las vistas previas).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
export HMI_LANG="${HMI_LANG:-$(sed -n 's/^HMI_LANG=//p' "$HERE/.env" 2>/dev/null | tail -1 || true)}"
. "$HERE/lib.sh"         # L: los mensajes en el idioma de la instalación
DOMINIO="" CERT="" KEY="" VISTAS="" PREFIJO="p-"
while [ $# -gt 0 ]; do
  case "$1" in
    --dominio|--domain) DOMINIO="$2"; shift 2 ;;
    --cert) CERT="$2"; shift 2 ;;
    --key) KEY="$2"; shift 2 ;;
    --vistas|--previews) VISTAS="$2"; shift 2 ;;
    --prefijo|--prefix) PREFIJO="$2"; shift 2 ;;
    -h|--help|--ayuda) echo "sudo $(L "deploy/instalar-nginx.sh --dominio hmi.casa.lan --cert /ruta/cert.crt --key /ruta/cert.key [--vistas casa.lan --prefijo hp-]" "deploy/instalar-nginx.sh --domain hmi.home.lan --cert /path/cert.crt --key /path/cert.key [--previews home.lan --prefix hp-]")"; exit 0 ;;
    *) echo "$(L "opción desconocida: $1" "unknown option: $1")" >&2; exit 2 ;;
  esac
done
[ -n "$DOMINIO" ] && [ -f "$CERT" ] && [ -f "$KEY" ] || { echo "$(L "Faltan --dominio, --cert o --key (o no existen los archivos)." "--domain, --cert or --key is missing (or the files don't exist).")" >&2; exit 2; }
[[ "$DOMINIO" =~ ^[a-z0-9.-]+$ ]] && [[ "$PREFIJO" =~ ^[a-z0-9-]+$ ]] || { echo "$(L "dominio o prefijo inválido" "invalid domain or prefix")" >&2; exit 2; }
VISTAS="${VISTAS:-${DOMINIO#*.}}"
command -v nginx >/dev/null || { echo "$(L "No está nginx instalado (apt install nginx / dnf install nginx / brew install nginx)." "nginx isn't installed (apt install nginx / dnf install nginx / brew install nginx).")" >&2; exit 1; }
ENV="$HERE/.env"
get() { grep -E "^$1=" "$ENV" 2>/dev/null | tail -1 | cut -d= -f2- || true; }
PUERTO="$(get HMI_PORT)"; PUERTO="${PUERTO:-8443}"
PV="$(get HMI_PREVIEW_PORT_HOST)"; PV="${PV:-8211}"
rx() { printf '%s' "$1" | sed 's/[.]/\\\\./g'; }
CONF=/etc/nginx/sites-available/hmi.conf
[ -d /etc/nginx/sites-available ] || CONF=/etc/nginx/conf.d/hmi.conf
sed -e "s#@DOMINIO@#$DOMINIO#g" -e "s#@CERT@#$CERT#g" -e "s#@KEY@#$KEY#g" -e "s#@PUERTO@#$PUERTO#g" \
    -e "s#@PUERTO_VISTAS@#$PV#g" -e "s#@PREFIJO@#$PREFIJO#g" -e "s#@DOMINIO_VISTAS@#$VISTAS#g" \
    -e "s#@PREFIJO_RX@#$(rx "$PREFIJO")#g" -e "s#@DOMINIO_VISTAS_RX@#$(rx "$VISTAS")#g" \
    "$HERE/nginx-hmi.conf.tmpl" > "$CONF"
chmod 644 "$CONF"
[ "$CONF" = /etc/nginx/sites-available/hmi.conf ] && ln -sf ../sites-available/hmi.conf /etc/nginx/sites-enabled/hmi.conf
if ! nginx -t; then
  echo "$(L "La configuración no pasó la prueba de nginx: no se aplicó nada. Revisá $CONF." "The configuration didn't pass nginx's test: nothing was applied. Check $CONF.")" >&2
  rm -f /etc/nginx/sites-enabled/hmi.conf
  exit 1
fi
systemctl reload nginx 2>/dev/null || nginx -s reload
# deploy/.env: la HMI detrás de nginx
touch "$ENV"
set_env() { grep -q "^$1=" "$ENV" && sed -i "s#^$1=.*#$1=$2#" "$ENV" || echo "$1=$2" >> "$ENV"; }
set_env HMI_BIND 127.0.0.1; set_env HMI_TLS 0; set_env HMI_BEHIND_PROXY 1
set_env HMI_PREVIEW_DOMAIN "$VISTAS"; set_env HMI_PREVIEW_PREFIX "$PREFIJO"
chown --reference="$HERE" "$ENV" 2>/dev/null || true
echo "$(L "Listo: https://$DOMINIO (vistas previas en https://${PREFIJO}<proyecto>.$VISTAS). Ahora: ./hmictl arrancar" "Done: https://$DOMINIO (previews at https://${PREFIJO}<project>.$VISTAS). Now: ./hmictl start")"
