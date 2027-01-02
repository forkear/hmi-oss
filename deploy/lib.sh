# Funciones compartidas por construir.sh, hmictl e instalar (se cargan desde la carpeta de la HMI).
env_de()     { [ ! -f deploy/.env ] || sed -n "s/^$1=//p" deploy/.env | tail -1; }     # recién bajada todavía no hay .env
# La zona horaria de esta máquina ("" = no se sabe): sin ella los contenedores viven en UTC y las reuniones de las 8 son a otra hora
zona_horaria() {
  local z; z="$(cat /etc/timezone 2>/dev/null || true)"
  [ -n "$z" ] || z="$(readlink /etc/localtime 2>/dev/null | sed -n 's#.*/zoneinfo/##p' || true)"
  printf '%s' "$z" | grep -xE '[A-Za-z0-9_+/-]{1,60}' || true
}
version_de() { sed -n "s/^$1=//p" deploy/versions | tail -1; }
poner_env()  {
  local t; t="$(mktemp deploy/.env.XXXXXX)"; chmod 600 "$t"
  { grep -v "^$1=" deploy/.env 2>/dev/null || true; [ -z "$2" ] || echo "$1=$2"; } > "$t" && mv "$t" deploy/.env
}
# De vieja a nueva (una versión vX.Y.Z por línea). Hermes numeraba por fecha (v2026.9.24) y después volvió a empezar en
# v1.0.0: las de fecha son las más viejas, aunque el número sea más grande.
ordenar_versiones() { awk -F. '{m=$1; sub(/^v/,"",m); print (m>=2000 ? 0 : 1), m, $2, $3, $0}' | sort -k1,1n -k2,2n -k3,3n -k4,4n | awk '{print $5}'; }
mas_nueva()  { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | ordenar_versiones | tail -1)" = "$1" ]; }

# La versión de Hermes que corresponde: la elegida por el usuario, salvo que la HMI ya traiga una más nueva.
elegir_hermes() {
  local base; base="$(version_de HERMES_REF)"
  HERMES_REF="${HERMES_REF:-$(env_de HERMES_REF)}"; HERMES_COMMIT="${HERMES_COMMIT:-$(env_de HERMES_COMMIT)}"
  [ -n "${HERMES_ELEGIDA:-}" ] && return 0          # la está probando deploy/hermes.sh
  if [ -z "$HERMES_REF" ] || [ -z "$HERMES_COMMIT" ] \
     || { [ "$(env_de HERMES_BASE)" != "$base" ] && ! mas_nueva "$HERMES_REF" "$base"; }; then
    HERMES_REF="$base"; HERMES_COMMIT="$(version_de HERMES_COMMIT)"
  fi
}

# La de Syndicoder: la que se eligió desde la app, hasta que la HMI traiga otra probada.
es_version() { [[ "$1" =~ ^[0-9a-f]{40}$ ]]; }
elegir_syndicoder() {
  local mia; mia="$(env_de SYNDICODER)"
  if es_version "$mia" && [ "$(env_de SYNDICODER_BASE)" = "$(version_de SYNDICODER)" ]; then printf '%s' "$mia"; else version_de SYNDICODER; fi
}

# Borra lo que la HMI dejó de usar: sus imágenes sin nombre y los Hermes que no son el actual ni el anterior.
# Sin forzar: Docker se niega a borrar lo que está en uso. Las imágenes de otros proyectos no se tocan.
limpiar_imagenes() {
  local n=0 id r
  elegir_hermes
  for id in $(docker images -q --no-trunc -f dangling=true -f label=hmi.image=1 | sort -u); do
    docker rmi "$id" >/dev/null 2>&1 && n=$((n + 1)) || true
  done
  for r in $(docker images --format '{{.Tag}}' hmi-hermes); do
    case "$r" in "$HERMES_REF"|"$(env_de HERMES_ANTERIOR)") ;; *) docker rmi "hmi-hermes:$r" >/dev/null 2>&1 && n=$((n + 1)) || true ;; esac
  done
  echo "$n"
}

# 75 → «1 min 15 s»
duracion() { if [ "$1" -lt 60 ]; then echo "$1 s"; else echo "$(($1 / 60)) min $(($1 % 60)) s"; fi; }

# Colores solo en una terminal (y nunca con NO_COLOR), para que la salida se pueda guardar o filtrar.
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then C=$'\033[96m'; M=$'\033[95m'; G=$'\033[93m'; D=$'\033[2m'; B=$'\033[1m'; O=$'\033[0m'
else C= M= G= D= B= O=; fi

# El cartel. La carita cuenta cómo está todo: bien | mal | dormida
cartel() {
  local ojos="◉   ◉" boca="╰───╯"
  case "${1:-bien}" in mal) ojos="×   ×"; boca="╭───╮" ;; dormida) ojos="─   ─"; boca=" ─── " ;; esac
  printf '\n'
  printf '  %s██╗  ██╗███╗   ███╗██╗%s        %s╷%s\n' "$C" "$O" "$G" "$O"
  printf '  %s██║  ██║████╗ ████║██║%s   %s╭────┴────╮%s\n' "$C" "$O" "$M" "$O"
  printf '  %s███████║██╔████╔██║██║%s   %s│  %s%s%s  │%s\n' "$C" "$O" "$M" "$G" "$ojos" "$M" "$O"
  printf '  %s██╔══██║██║╚██╔╝██║██║%s   %s│  %s%s%s  │%s\n' "$C" "$O" "$M" "$G" "$boca" "$M" "$O"
  printf '  %s██║  ██║██║ ╚═╝ ██║██║%s   %s╰──┬───┬──╯%s\n' "$C" "$O" "$M" "$O"
  printf '  %s╚═╝  ╚═╝╚═╝     ╚═╝╚═╝%s   %s═══╧═══╧═══%s\n' "$C" "$O" "$M" "$O"
  printf '  %s%s%s\n' "$D" "${2:-}" "$O"
}

# Idioma de los mensajes: L "castellano" "english". Lo elige ./instalar y queda en deploy/.env (HMI_LANG).
IDIOMA="${HMI_LANG:-}"                     # el que eligió el Dueño en la app (data/idioma) vale más que el de la instalación
[ -n "$IDIOMA" ] || IDIOMA="$(cat "$(env_de HMI_HOME 2>/dev/null)/data/idioma" 2>/dev/null || env_de HMI_LANG 2>/dev/null || true)"
L() { if [ "${IDIOMA:-es}" = en ]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }

# ---- cómo está la HMI (hermes.sh, respaldo.sh y actualizar.sh; cada uno define `falla`)
ocupada() {
  docker exec -i hmi-app python - <<'P' 2>/dev/null || true
import sqlite3
from hmi.config import settings
c = sqlite3.connect(f"file:{settings.hermes_home / 'kanban.db'}?mode=ro", uri=True, timeout=5)
n = c.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('running', 'claimed')").fetchone()[0]
print(n or "")
P
}
sin_tareas() {
  local n; n="$(ocupada)"
  [ -z "$n" ] || falla "$(L "hay $n tarea(s) en curso: esperá a que terminen o pausalas en la app, y probá de nuevo" "there are $n task(s) in progress: wait for them to finish or pause them in the app, and try again")"
}
sana() {      # ¿responden Hermes y la app?
  local i
  for i in $(seq 1 60); do
    if docker exec hmi-app python -c "
import sys, httpx
from hmi.config import settings
sys.exit(0 if httpx.get(settings.hermes_url + '/health', headers={'Authorization': 'Bearer ' + settings.hermes_key}, timeout=4).status_code == 200 else 1)" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  return 1
}

# Lo que ve la app en Sistema → Versiones mientras se busca o se instala una versión nueva: líneas clave=valor en
# HMI_HOME/actualizador/estado (o el que diga $ESTADO_EN: Hermes tiene el suyo). La carpeta la puede escribir la app, así que nunca se escribe a través de un enlace.
# avanza DESDE HASTA SEGUNDOS: por dónde va la barra al empezar un paso, hasta dónde llega y lo que suele tardar
avanza() { AVANCE="${1:-}"; HASTA="${2:-}"; DURA="${3:-}"; }
estado_app() {       # estado_app situación [mensaje]   (los cambios, uno por línea, en $CAMBIOS)
  local d t f; d="$(env_de HMI_HOME)/actualizador"
  [ ! -L "$d" ] && mkdir -p "$d" 2>/dev/null && [ -d "$d" ] || return 0
  t="$(mktemp "$d/.estado.XXXXXX")" || return 0
  { echo "situacion=$1"; echo "cuando=$(date +%s)"; echo "mensaje=$(printf '%s' "${2:-}" | tr '\n' ' ' | cut -c1-400)"
    echo "respaldo=${RESPALDO_HECHO:-}"
    [ "$1" != actualizando ] || printf 'avance=%s\nhasta=%s\ndura=%s\n' "${AVANCE:-0}" "${HASTA:-0}" "${DURA:-0}"
    [ ! -f "$(env_de HMI_HOME)/respaldos/hermes-antes.tar" ] || echo "hermes_anterior=$(env_de HERMES_ANTERIOR)"
    echo "syndicoder_anterior=$(env_de SYNDICODER_ANTERIOR)"
    [ -z "${CAMBIOS:-}" ] || printf '%s\n' "$CAMBIOS" | head -20 | cut -c1-160 | sed 's/^/cambio=/'; } > "$t"
  chmod 644 "$t"; f="$d/${ESTADO_EN:-estado}"; [ ! -d "$f" ] || rm -rf "$f"; mv -f "$t" "$f" 2>/dev/null || rm -f "$t"
}

# ---- las redes internas. Si no se le dice cuál, Docker toma una cualquiera, incluso 192.168.x: si es la de la casa, la máquina
# manda las respuestas hacia adentro de Docker y queda sin acceso (ni la HMI ni SSH). Por eso se eligen acá, chicas y poco usadas.
rutas_de_afuera() { ip -4 route show table all type unicast 2>/dev/null | awk '{d=""; for (i=2;i<NF;i++) if ($i=="dev") d=$(i+1)} d !~ /^(br-|docker|veth)/ && $1 ~ /^[0-9]/ {print $1}' || true; }
redes_docker()    { docker network ls -q 2>/dev/null | xargs -r docker network inspect -f '{{range .IPAM.Config}}{{println .Subnet}}{{end}}' 2>/dev/null | grep -E '^[0-9.]+/[0-9]+$' || true; }
# ¿$1 se pisa con alguna de las que llegan por la entrada? Lo de menos de /8 es «todo internet» de una VPN: no cuenta
se_pisa() {
  awk -v r="$1" 'function n(ip, a) {split(ip,a,"."); return ((a[1]*256+a[2])*256+a[3])*256+a[4]}
    BEGIN {split(r,x,"/"); rn=n(x[1]); rp=x[2]}
    NF {p=split($1,y,"/")>1 ? y[2] : 32; if (p<8) next; m=2^(32-(p<rp?p:rp)); if (int(n(y[1])/m)==int(rn/m)) f=1}
    END {exit !f}'
}
# fijar_red VARIABLE RED CANDIDATA…   deja en VARIABLE la que corresponde: la pedida, la que ya tiene si no molesta, o la primera
# libre. Lee y escribe con $LEER y $PONER. Si la red ya existía con otra, MUDAR=1: hay que volver a crearla.
fijar_red() {
  local var="$1" red="$2" pedida actual nueva="" c afuera ocupadas; shift 2
  pedida="$("$LEER" "$var")"; afuera="$(rutas_de_afuera)"
  actual="$(docker network inspect -f '{{range .IPAM.Config}}{{println .Subnet}}{{end}}' "$red" 2>/dev/null | grep -E '^[0-9.]+/[0-9]+$' | head -1 || true)"
  if [ -n "$pedida" ] && ! se_pisa "$pedida" <<< "$afuera"; then nueva="$pedida"
  elif [ -n "$actual" ] && ! printf '192.168.0.0/16\n%s\n' "$afuera" | se_pisa "$actual"; then nueva="$actual"
  else
    ocupadas="$(printf '%s\n%s\n%s\n' "$afuera" "$(redes_docker)" "${FIJADAS:-}")"
    for c in "$@"; do if ! se_pisa "$c" <<< "$ocupadas"; then nueva="$c"; break; fi; done
    [ -n "$nueva" ] || nueva="${pedida:-$1}"
  fi
  FIJADAS="${FIJADAS:-}"$'\n'"$nueva"
  [ "$pedida" = "$nueva" ] || "$PONER" "$var" "$nueva"
  [ -z "$actual" ] || [ "$actual" = "$nueva" ] || MUDAR=1
}
