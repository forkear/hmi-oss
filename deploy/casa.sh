#!/usr/bin/env bash
# La casa de las aplicaciones: donde queda andando lo que se publica desde HMI. En la misma máquina o en otra.
#   ./hmictl infra …                 (en una máquina con HMI)
#   ./instalar --aplicaciones       (en una máquina que solo va a tener las aplicaciones)
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
CENV="${CASA_ENV:-casa/.env}"
de()    { [ ! -f "$CENV" ] || sed -n "s/^$1=//p" "$CENV" | tail -1; }
poner() { local t; t="$(mktemp "$CENV.XXXXXX")"; chmod 600 "$t"; { grep -v "^$1=" "$CENV" 2>/dev/null || true; echo "$1=$2"; } > "$t" && mv "$t" "$CENV"; }
falta() { [ -n "$(de "$1")" ] || poner "$1" "$2"; }
[ -n "$IDIOMA" ] || IDIOMA="$(de HMI_LANG)"
ok()    { printf '   %s✓%s %s\n' "$C" "$O" "$1"; }
falla() { printf '   %s✗%s %s\n' "$M" "$O" "$1" >&2; exit 1; }
DC=(docker compose -f casa/compose.yaml --env-file "$CENV")
instalada() { [ -f "$CENV" ] || falla "$(L "las aplicaciones todavía no tienen dónde vivir en esta máquina: ./hmictl infra instalar" "this machine has no place for the applications yet: ./hmictl infra install")"; }

ips() {          # las de esta máquina, sin las redes internas de Docker; la de la VPN, al final
  ip -4 -o addr show scope global 2>/dev/null | awk '$2 !~ /^(br-|docker|veth|virbr|podman)/ {split($4,a,"/"); print (a[1] ~ /^100\./ ? 1 : 0), a[1]}' | sort -s -k1,1 | cut -d' ' -f2 || true
}

armar() {        # armar [--pull]: con --pull, sobre las imágenes base de hoy
  local tag; tag="$(cat VERSION)"
  docker build -q ${1:-} -f casa/app/Dockerfile -t "hmi-casa-app:$tag" casa/app >/dev/null
  docker build -q ${1:-} -f casa/Dockerfile -t "hmi-casa:$tag" casa >/dev/null
  poner CASA_IMAGE "hmi-casa:$tag"; poner CASA_APP_IMAGE "hmi-casa-app:$tag"; poner CASA_VERSION "$tag"
}
redes() {        # los números de las redes internas, sin pisar los de la casa
  local p MUDAR=0; p="$(de CASA_PREFIJO)"; LEER=de; PONER=poner
  fijar_red CASA_RED_AFUERA "$p-afuera" 172.31.246.0/24 10.215.{0..19}.0/24
  fijar_red CASA_RED_BASE "$p-base" 172.31.247.0/24 10.215.{0..19}.0/24
  [ -n "$(de CASA_SUBNET)" ] || fijar_red CASA_SUBNET "" 10.213.0.0/16 10.{217..229}.0.0/16
  # las aplicaciones siguen: tienen su propia red, y el encargado las vuelve a conectar
  [ "$MUDAR" = 0 ] || "${DC[@]}" down >/dev/null 2>&1 || true
}
levantar() {
  redes
  "${DC[@]}" up -d --build >/dev/null 2>&1 || "${DC[@]}" up -d --build
  local i p; p="$(de CASA_PREFIJO)"
  for i in $(seq 1 40); do
    docker exec "$p-puerta" python -c "import socket; socket.create_connection(('127.0.0.1', $(de CASA_API)), 2)" >/dev/null 2>&1 \
      && [ -S "$(de CASA_HOME)/puerta/encargado.sock" ] && return 0
    sleep 1
  done
  "${DC[@]}" logs --tail 20 >&2; falla "$(L "no arrancó" "it didn't start")"
}
clave() { docker exec "$(de CASA_PREFIJO)-puerta" python -m casa.puerta clave; }
direccion() { local h; h="$(ips | head -1)"; h="${h:-$(de CASA_HOSTS | tr ' ' '\n' | head -1)}"; echo "${h:-$(hostname)}"; }      # la de ahora: el router puede darle otra
vinculo() { docker exec "$(de CASA_PREFIJO)-puerta" python -m casa.puerta vinculo "$(direccion)" "$@"; }      # el código en el primer renglón y después el QR
mostrar_conexion() {     # con «clave», también la que no vence
  local v; v="$(vinculo $([ "${TERM:-}" != linux ] || echo --grande))" || falla "$(L "no está en marcha: ./hmictl infra arrancar" "it isn't running: ./hmictl infra start")"
  printf '\n   %s%s%s\n' "$C$B" "$(L "Para conectarla: en HMI, Más → Servidores → Agregar un servidor, y escaneá el QR" "To connect it: in HMI, More → Servers → Add a server, and scan the QR code")" "$O"
  if [ -t 1 ]; then printf '\n'; tail -n +2 <<< "$v" | sed 's/^/   /'; printf '\n   %s\n' "$(L "¿Sin cámara? Escribí esto en el mismo lugar:" "No camera? Type this in the same place:")"
  else printf '   %s\n' "$(L "El QR se ve con: ./hmictl infra clave" "See the QR code with: ./hmictl infra key")"; fi
  printf '   %-11s %shttps://%s:%s%s\n' "$(L Dirección Address)" "$B" "$(direccion)" "$(de CASA_API)" "$O"
  printf '   %-11s %s%s%s   %s\n' "$(L Código Code)" "$B" "$(head -1 <<< "$v")" "$O" "$(L "(sirve una sola vez, por un día)" "(works once, for a day)")"
  [ "${1:-}" != clave ] || printf '   %-11s %s   %s\n' "$(L Clave Key)" "$(clave)" "$(L "(la que no vence, para una HMI anterior)" "(the one that doesn't expire, for an older HMI)")"
  printf '\n'
}

case "${1:-estado}" in
  instalar|install)
    shift
    CARPETA="" DOMINIO="" NOMBRES=""
    while [ $# -gt 0 ]; do case "$1" in
      --carpeta|--folder) CARPETA="$2"; shift 2 ;;
      --dominio|--domain) DOMINIO="$2"; shift 2 ;;
      --nombres|--names) NOMBRES="$2"; shift 2 ;;
      *) falla "$(L "opción desconocida: $1" "unknown option: $1")" ;;
    esac; done
    docker compose version >/dev/null 2>&1 || falla "$(L "falta Docker con Compose" "Docker with Compose is missing")"
    [ -z "$DOMINIO" ] || [[ "$DOMINIO" =~ ^[a-z0-9.-]+$ ]] || falla "$(L "dominio inválido" "invalid domain")"
    [ -z "$NOMBRES" ] || [[ "$NOMBRES" =~ ^[a-z0-9-]*$ ]] || falla "$(L "nombre inválido" "invalid name")"
    touch "$CENV"; chmod 600 "$CENV"
    CARPETA="${CARPETA:-$(de CASA_HOME)}"; CARPETA="${CARPETA:-$HOME/hmi-casa}"
    mkdir -p "$CARPETA"/{puerta,entrada,publico,sitios,apps,respaldos}; CARPETA="$(cd "$CARPETA" && pwd -P)"
    case "$CARPETA" in *[\$\"\'\#:\`\ ]*) falla "$(L "la carpeta tiene caracteres que no se pueden usar" "the folder has characters that can't be used")" ;; esac
    [ -s "$CARPETA/puerta-pg" ] || { (umask 077; openssl rand -hex 24 > "$CARPETA/puerta-pg"); }
    falta CASA_PREFIJO casa; poner CASA_HOME "$CARPETA"; poner CASA_UID "$(id -u)"; poner CASA_GID "$(id -g)"
    falta CASA_PUERTOS 8470-8489; falta CASA_API 8490; falta CASA_PUERTO_NGINX 8212;
    falta CASA_TZ "$(zona_horaria)"; poner HMI_LANG "${IDIOMA:-es}"
    falta CASA_HOSTS "$(echo $(ips) "$(hostname -s)" "$(hostname -s).local" host.docker.internal)"
    [ -z "$DOMINIO" ] || poner CASA_DOMINIO "$DOMINIO"
    [ -z "$NOMBRES" ] || poner CASA_NOMBRES "$NOMBRES"
    echo "   $(L "Armo las imágenes (la primera vez tarda unos minutos)…" "Building the images (the first time takes a few minutes)…")"
    armar; levantar
    ok "$(L "Infra está en marcha, en $CARPETA" "Infra is running, in $CARPETA")"
    # con HMI en esta misma máquina, se conecta sola
    if [ "$CENV" = casa/.env ] && [ -f deploy/.env ] \
       && docker exec hmi-app /opt/hmi/deploy/entry.sh python -m hmi.casa "https://host.docker.internal:$(de CASA_API)" "$(clave)" >/dev/null 2>&1; then
      ok "$(L "conectada a esta HMI: ya podés tocar «Usar todos los días» en un proyecto" "connected to this HMI: you can now tap “Use every day” in a project")"
    else mostrar_conexion; fi
    if command -v systemctl >/dev/null 2>&1 && ! deploy/instalar-servidor.sh --revisar 2>/dev/null; then
      echo "   $(L "Para ver y actualizar esta máquina desde HMI:" "To see and update this machine from HMI:") sudo deploy/instalar-servidor.sh"
    fi ;;
  actualizar|update)
    instalada; armar; levantar; ok "$(L "actualizada; las aplicaciones siguieron andando" "updated; the applications kept running")" ;;
  renovar|renew)      # lo mismo, con Python, Node y Postgres al día: las aplicaciones se reinician una por una
    instalada
    armar --pull; "${DC[@]}" build -q --pull proxy postgres; levantar
    docker exec "$(de CASA_PREFIJO)-puerta" python -m casa.puerta renovar || falla "$(L "no pude renovar las aplicaciones" "I couldn't renew the applications")"
    for i in $(docker images -q --no-trunc -f dangling=true -f label=hmi.image=1 | sort -u); do docker rmi "$i" >/dev/null 2>&1 || true; done
    ok "$(L "contenedores al día" "containers up to date")" ;;
  clave|key)          instalada; mostrar_conexion clave ;;
  vinculo)            instalada; v="$(vinculo "${@:2}")"; [ -z "$v" ] || printf '%s\n%s\n' "$(direccion)" "$v" ;;      # para la pantalla de la máquina: dirección, código y QR. --pendiente: nada si ya está conectada; --grande: para el monitor
  cambiar-clave|new-key)
    instalada
    nueva="$(docker exec "$(de CASA_PREFIJO)-puerta" python -m casa.puerta clave-nueva)" || falla "$(L "no pude cambiarla: ¿está en marcha? ./hmictl infra arrancar" "I couldn't change it: is it running? ./hmictl infra start")"
    ok "$(L "clave cambiada: la de antes ya no sirve. Las aplicaciones y quienes las usan siguen igual" "key changed: the old one no longer works. The applications and the people using them are not affected")"
    if [ -f deploy/.env ] && docker exec hmi-app /opt/hmi/deploy/entry.sh python -m hmi.casa "$nueva" >/dev/null 2>&1; then
      ok "$(L "la HMI de esta máquina ya usa la nueva" "the HMI on this machine already uses the new one")"
    else mostrar_conexion; fi ;;
  estado|status)      instalada; "${DC[@]}" ps --format 'table {{.Name}}\t{{.Status}}'
                      docker ps -a --filter "label=casa=$(de CASA_PREFIJO)" --format '{{.Names}}\t{{.Status}}' ;;
  arrancar|start)     instalada; levantar ;;
  reiniciar|restart)  instalada; "${DC[@]}" restart -t 5 puerta encargado proxy; levantar ;;
  # también las aplicaciones: son contenedores aparte, que por eso no se cortan al actualizar la casa
  parar|stop)         instalada; "${DC[@]}" stop -t 5; docker ps -q --filter "label=casa=$(de CASA_PREFIJO)" | xargs -r docker stop >/dev/null ;;
  logs)               instalada; "${DC[@]}" logs --tail 100 -f "${@:2}" ;;
  *) echo "$(L "Uso: ./hmictl infra [instalar | estado | clave | cambiar-clave | actualizar | renovar | arrancar | parar | reiniciar | logs]" "Usage: ./hmictl infra [install | status | key | new-key | update | renew | start | stop | restart | logs]")" >&2; exit 2 ;;
esac
