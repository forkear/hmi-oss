#!/usr/bin/env bash
# La copia de seguridad en otro disco. Lo llama el servicio de esta máquina (deploy/actualizador.sh) cuando la app lo pide:
#   lugares    anota qué discos hay            ver        qué copias tiene uno
#   hacer      copia todo, cifrado             recuperar  vuelve a una copia
# La app elige el disco y cuántas guardar, y acá se vuelve a mirar: solo sirve uno que esté en la lista de backup_box.places
# (USB o montado aparte, nunca el del sistema). Al disco le escribe un contenedor sin red que no ve nada más.
# En HMI_HOME/copias:  config (lugar, guardar) · clave · pedido (lugar, cual) · clave-pedido · discos.json · hay.json · estado · ultimo (la última que salió bien)
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
CASA="$(env_de HMI_HOME)"; D="$CASA/copias"; IMG="$(env_de HMI_IMAGE)"; IMG="${IMG:-hmi:latest}"
RESP="${HMI_RESPALDOS:-$(env_de HMI_RESPALDOS)}"; RESP="${RESP:-$CASA-respaldos}"
[ -n "$CASA" ] && [ -d "$CASA/data" ] && [ ! -L "$D" ] || exit 1
umask 077; mkdir -p "$D"
QUE="${1:-}"; TMP=""

dejar() {        # dejar ARCHIVO: lo que llega, de una vez. La carpeta la escribe la app: nunca a través de un enlace
  local t; mkdir -p "$D"; t="$(mktemp "$D/.$1.XXXXXX")"; cat > "$t"; [ ! -d "$D/$1" ] || rm -rf "${D:?}/$1"; mv -fT "$t" "$D/$1"
}
estado() {       # estado SITUACION [PASO o código] [detalle]
  { echo "situacion=$1"; echo "que=$QUE"; echo "cuando=$(date +%s)"; echo "paso=${2:-}"; echo "detalle=$(printf '%s' "${3:-}" | tr '\n' ' ' | cut -c1-300)"; } | dejar estado
}
fin() { estado fallo "$1" "${2:-}"; exit 1; }
de() { [ -f "$D/$1" ] && [ ! -L "$D/$1" ] && head -c 2000 "$D/$1" | sed -n "s/^$2=//p" | head -1 || true; }
campo() { sed -n "s/.*\"$1\": \"\{0,1\}\([^\",}]*\).*/\1/p" <<< "$2" | head -1; }
discos() {
  printf '{"discos": %s, "montajes": %s}\n' "$(lsblk -Jb --tree -o NAME,PATH,UUID,LABEL,FSTYPE,SIZE,FSAVAIL,TRAN,RM,HOTPLUG,RO,MODEL,MOUNTPOINTS,TYPE 2>/dev/null || echo '{}')" \
    "$(findmnt -Jb --real -o TARGET,SOURCE,FSTYPE,SIZE,AVAIL,OPTIONS 2>/dev/null || echo '{}')"
}
caja() {         # caja ORDEN [opciones de docker --] argumentos…: backup_box en su contenedor, con el disco elegido en CLASE, FS y DONDE
  local orden="$1" ops=(); shift
  while [ "$1" != -- ]; do ops+=("$1"); shift; done; shift
  if [ "$CLASE" = usb ]; then ops+=(--device "$DONDE" --cap-add SYS_ADMIN --cap-add DAC_OVERRIDE --cap-add FOWNER --cap-add CHOWN --security-opt apparmor=unconfined --tmpfs /usb)
  else ops+=(--mount "type=bind,src=$DONDE,dst=/usb" --user "$(id -u):$(id -g)"); fi
  docker run --rm --network none --read-only --cap-drop ALL --memory 512m --tmpfs /tmp:mode=1777 "${ops[@]}" --entrypoint python "$IMG" -m hmi.backup_box "$orden" "$CLASE" "$DONDE" "$FS" "$@"
}
elegir() {       # elegir LUGAR → CLASE, FS y DONDE
  local r; r="$(discos | docker run --rm -i --network none --cap-drop ALL --entrypoint python "$IMG" -m hmi.backup_box elegir "$1")" || fin "$(campo error "$r")"
  read -r CLASE FS DONDE <<< "$r"
}
pedir() { local s; if s="$(caja "$@")"; then SALIDA="$s"; else fin "$(campo error "$s")" "$(campo detail "$s")"; fi; }
infra() { [ -f casa/.env ] && docker inspect -f '{{.State.Running}}' "$(sed -n 's/^CASA_PREFIJO=//p' casa/.env)-encargado" 2>/dev/null | grep -qx true; }
encargado() { docker exec -i "$(sed -n 's/^CASA_PREFIJO=//p' casa/.env)-encargado" python -m casa.encargado "$@"; }
trap '[ -z "$TMP" ] || rm -rf "$TMP"' EXIT
trap 'fin interno "línea $LINENO"' ERR

case "$QUE" in
lugares) discos | dejar discos.json ;;

ver)
  estado mirando; elegir "$(de pedido lugar)"
  pedir ver -- ; printf '%s\n' "$SALIDA" | dejar hay.json; discos | dejar discos.json; estado listo ;;

hacer)
  estado copiando mirar
  [ -s "$D/clave" ] && [ ! -L "$D/clave" ] || fin sin_clave
  elegir "$(de config lugar)"; pedir probar --                 # antes de parar nada
  [ -z "$(ocupada)" ] || fin ocupada
  estado copiando juntar
  mkdir -p "$RESP"; rm -rf "$RESP"/hmi-*-copia "$RESP"/.copia-*; TMP="$(mktemp -d "$RESP/.copia-XXXXXX")"
  HMI_NOMBRE_EN="$TMP/nombre" deploy/respaldo.sh crear -copia > "$TMP/salida" 2>&1 || fin respaldo "$(tail -1 "$TMP/salida")"
  N="$(cat "$TMP/nombre")"; mkdir "$TMP/de"; mv "$RESP/$N" "$TMP/de/"
  CON=0 MAL=""
  if infra; then estado copiando infra; encargado exportar > "$TMP/de/infra.tar" 2> "$TMP/salida" || fin infra "$(tail -1 "$TMP/salida")"; CON=1; MAL="$(sed -n 's/^FALTA //p' "$TMP/salida")"; fi
  estado copiando guardar
  MAQ="$(hostname -s | tr 'A-Z_' 'a-z-' | tr -cd 'a-z0-9-' | sed 's/^-*//' | cut -c1-32)"; ID="$(cat /etc/machine-id 2>/dev/null || hostname)"
  G="$(de config guardar)"; [[ "$G" =~ ^[1-9][0-9]?$ ]] || G=7
  chmod -R a+rX "$TMP/de"; chmod 755 "$TMP"                    # lo lee el contenedor; $RESP es 700
  cp "$D/clave" "$TMP/clave"; chmod 644 "$TMP/clave"
  pedir guardar -v "$TMP/de:/de:ro" -v "$TMP/clave:/clave:ro" -- "${MAQ:-hmi}-$(printf %s "$ID" | sha256sum | cut -c1-6)" "$G" "$(cat VERSION)" "$CON" "$CASA"
  { echo "cuando=$(date +%s)"; for k in bytes free copies; do echo "$k=$(campo $k "$SALIDA")"; done; echo "infra=$CON"; echo "mal=$MAL"; echo "lugar=$(de config lugar)"; } | dejar ultimo
  estado listo ;;

recuperar)
  CUAL="$(de pedido cual)"; [[ "$CUAL" =~ ^[a-z0-9][a-z0-9-]{0,40}/[0-9]{8}-[0-9]{6}$ ]] || fin pedido
  estado recuperando abrir; elegir "$(de pedido lugar)"
  [ -s "$D/clave-pedido" ] && [ ! -L "$D/clave-pedido" ] || fin clave
  [ -z "$(ocupada)" ] || fin ocupada
  mkdir -p "$RESP"; TMP="$(mktemp -d "$RESP/.copia-XXXXXX")"; mkdir "$TMP/a"; mv "$D/clave-pedido" "$TMP/clave"
  chmod 755 "$TMP"; chmod 777 "$TMP/a"; chmod 644 "$TMP/clave"
  pedir sacar -v "$TMP/a:/a" -v "$TMP/clave:/clave:ro" -- "$CUAL"
  docker run --rm --network none --cap-drop ALL --cap-add CHOWN --cap-add DAC_OVERRIDE -v "$TMP/a:/a" --entrypoint chown "$IMG" -R "$(id -u):$(id -g)" /a
  chmod 700 "$TMP/a"
  N="$(cd "$TMP/a" && ls -d hmi-*-copia 2>/dev/null | head -1)"; [[ "$N" =~ ^hmi-[0-9]{8}-[0-9]{6}-copia$ ]] || fin danada
  DE="$(sed -n 's/^carpeta=//p' "$TMP/a/$N/info")"; [ "$DE" = "$CASA" ] || fin otra_carpeta "$DE"
  estado recuperando datos; rm -rf "${RESP:?}/$N"; mv "$TMP/a/$N" "$RESP/"
  # el programa y su configuración siguen siendo los de esta máquina: solo vuelven los datos
  HMI_SI=1 HMI_MI_ENV=1 deploy/respaldo.sh restaurar "$N" > "$TMP/salida" 2>&1 || { rm -rf "${RESP:?}/$N"; fin restaurar "$(tail -1 "$TMP/salida")"; }
  rm -rf "${RESP:?}/$N"; MAL=""
  if [ -s "$TMP/a/infra.tar" ]; then
    if infra; then
      estado recuperando infra
      MAL="$(encargado importar < "$TMP/a/infra.tar" 2> "$TMP/salida")" || fin infra "$(tail -1 "$TMP/salida")"
      # esta Infra tiene su propia clave: la HMI recuperada trae la de antes
      docker exec hmi-app /opt/hmi/deploy/entry.sh python -m hmi.casa "https://host.docker.internal:$(sed -n 's/^CASA_API=//p' casa/.env)" "$(docker exec "$(sed -n 's/^CASA_PREFIJO=//p' casa/.env)-puerta" python -m casa.puerta clave)" >/dev/null 2>&1 || true
      docker restart -t 5 "$(sed -n 's/^CASA_PREFIJO=//p' casa/.env)-puerta" >/dev/null 2>&1 || true      # lee de nuevo qué teléfonos entran
    else MAL="sin_infra"; fi
  fi
  estado recuperado "" "$MAL" ;;
*) echo "deploy/copias.sh lugares | ver | hacer | recuperar" >&2; exit 2 ;;
esac
