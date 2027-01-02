#!/usr/bin/env bash
# El servicio que cuida la máquina (Debian y parecidos). Lo instala deploy/instalar-servidor.sh, que lo copia a /usr/local/lib/hmi:
# corre como root, así que nunca se ejecuta desde una carpeta que otro pueda escribir.
#   - cada 6 horas anota qué hay para actualizar y si hay que reiniciar;
#   - cuando HMI o la casa dejan un pedido, hace una de cuatro cosas: mirar | actualizar | reiniciar | automaticas.
# No recibe paquetes, versiones ni comandos. Todo lo que toca en las carpetas de HMI y la casa, lo toca como su dueño.
set -uo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive PATH=/usr/sbin:/usr/bin:/sbin:/bin
CONF="${HMI_SERVIDOR_CONF:-/etc/hmi-servidor.conf}"
. "$CONF"                                                      # DUENO, REPO, IDIOMA y CARPETAS=( … )
REGISTRO="${HMI_SERVIDOR_LOG:-/var/log/hmi-servidor.log}"
APT=(apt-get -o DPkg::Lock::Timeout=600)
L()    { if [ "${IDIOMA:-es}" = en ]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
como() { if [ "$(id -u)" = 0 ]; then runuser -u "$DUENO" -- "$@"; else "$@"; fi; }

anotar() {      # anotar situación [mensaje]
  local c texto
  texto="$(printf '%s\n' "situacion=$1" "cuando=$(date +%s)" "mensaje=$(printf '%s' "${2:-}" | tr '\n' ' ' | cut -c1-280)" \
    "avance=${AVANCE:-0}" "detalle=1" "sistema=${SISTEMA:-}" "pendientes=${PENDIENTES:-0}" "seguridad=${SEGURIDAD:-0}" "reiniciar=${REINICIAR:-0}" "automaticas=${AUTOMATICAS:-0}" "apt=${CON_APT:-0}" "${PAQUETES:-}" "${INSTALADOS:-}")"
  for c in "${CARPETAS[@]}"; do
    # shellcheck disable=SC2016
    printf '%s\n' "$texto" | como sh -c 'cd "$1" && mkdir -p servidor && cd servidor && t="$(mktemp .estado.XXXXXX)" && cat > "$t" && chmod 644 "$t" && mv -f "$t" estado' sh "$c" || true
  done
}
# «apt-get -s upgrade» → paquete=nombre|versión de ahora|la nueva|1 si es de seguridad|qué es      (las de seguridad primero)
paquetes() {
  awk '
    FNR == NR { i = index($0, "\t"); que[substr($0, 1, i - 1)] = substr($0, i + 1); next }
    { n = $2; de = ""; k = 3; if ($3 ~ /^\[/) { de = $3; gsub(/[][]/, "", de); k = 4 }
      a = $k; sub(/^\(/, "", a); q = que[n]; gsub(/\|/, "/", q); s = tolower($0) ~ /security/ ? 1 : 0
      l = "paquete=" n "|" de "|" a "|" s "|" substr(q, 1, 90); if (s) print l; else resto = resto l "\n" }
    END { printf "%s", resto }' <(dpkg-query -W -f '${Package}\t${binary:Summary}\n' 2>/dev/null) <(printf '%s\n' "$1") | head -300
}
# lo último que se instaló, lo haya pedido HMI o no: la última tanda de apt que actualizó algo
instalados() {
  awk '
    /^Start-Date:/ { f = $2 " " $3 }
    /^Upgrade:/ { cuando = f; u = substr($0, 10) }
    END { if (u == "") exit; print "instalado_cuando=" cuando
      n = split(u, p, /\), /); for (i = 1; i <= n && i <= 300; i++) { split(p[i], x, / \(/); sub(/:.*/, "", x[1]); sub(/\)$/, "", x[2]); split(x[2], v, /, /)
        print "instalado=" x[1] "|" v[1] "|" v[2] "|0|" } }' "${HMI_SERVIDOR_HISTORIAL:-/var/log/apt/history.log}" 2>/dev/null \
    | while IFS= read -r l; do case "$l" in instalado_cuando=*) echo "instalado_cuando=$(date -d "${l#*=}" +%s 2>/dev/null || echo 0)" ;; *) printf '%s\n' "$l" ;; esac; done
}
# Corre apt contando por dónde va: lo escribe en un archivo (no en una tubería, que un programa que quede andando dejaría abierta)
con_avance() {
  local va="$REGISTRO.avance" quien ultimo tipo que pct nuevo antes=""
  : >"$va"
  "${APT[@]}" -o APT::Status-Fd=3 "$@" 3>"$va" >>"$REGISTRO" 2>&1 & quien=$!
  while kill -0 "$quien" 2>/dev/null; do
    sleep "${HMI_SERVIDOR_CADA:-2}"
    ultimo="$(grep -E '^(dl|pm)status:' "$va" 2>/dev/null | tail -1)"
    IFS=: read -r tipo que _ <<< "$ultimo"
    # un nombre con arquitectura (libx:amd64) corre los campos: el número es el último que esté solo entre dos puntos
    pct="$(printf '%s' "$ultimo" | sed -nE 's/^[a-z]+:.*:([0-9]+)(\.[0-9]+)?:.*/\1/p')"
    [ -n "$pct" ] && [ "$pct" -le 100 ] || continue
    if [ "$tipo" = dlstatus ]; then AVANCE=$((5 + pct * 35 / 100)); nuevo="$(L "Descargando" "Downloading")"
    else AVANCE=$((40 + pct * 50 / 100)); [ "$que" != dpkg-exec ] || que=""; nuevo="$(L "Instalando" "Installing")${que:+ $que}"; fi
    [ "$AVANCE$nuevo" = "$antes" ] || { antes="$AVANCE$nuevo"; anotar trabajando "$nuevo"; }
  done
  rm -f "$va"; wait "$quien"
}
contar() {      # cómo está la máquina ahora
  AVANCE=0; PAQUETES=""; INSTALADOS=""
  SISTEMA="$(. /etc/os-release 2>/dev/null; printf '%s' "${PRETTY_NAME:-Linux}")"
  local r nuevo lista
  r="$(uname -r)"; REINICIAR=0; CON_APT=0; PENDIENTES=0; SEGURIDAD=0; AUTOMATICAS=0
  # el núcleo instalado más nuevo del mismo tipo que el que está corriendo
  nuevo="$(ls /boot/vmlinuz-*-"${r##*-}" 2>/dev/null | sed 's#.*/vmlinuz-##' | sort -V | tail -1)"
  if [ -e /run/reboot-required ] || { [ -n "$nuevo" ] && [ "$nuevo" != "$r" ]; }; then REINICIAR=1; fi
  command -v apt-get >/dev/null 2>&1 || return 0
  CON_APT=1
  lista="$(apt-get -s -o Debug::NoLocking=1 upgrade --with-new-pkgs 2>/dev/null | grep '^Inst ' || true)"
  PAQUETES="$([ -z "$lista" ] || paquetes "$lista")"; INSTALADOS="$(instalados)"
  PENDIENTES="$(printf '%s' "$lista" | grep -c . || true)"
  SEGURIDAD="$(printf '%s' "$lista" | grep -ci 'security' || true)"
  if [ -x /usr/bin/unattended-upgrade ] && apt-config dump 2>/dev/null | grep -q '^APT::Periodic::Unattended-Upgrade "[1-9]'; then AUTOMATICAS=1; fi
}
fallo() { contar; anotar fallo "$1"; exit 1; }

exec 9>"${HMI_SERVIDOR_LOCK:-/run/hmi-servidor.lock}"; flock -w 30 9 || exit 0
QUE=mirar
for c in "${CARPETAS[@]}"; do
  p="$(como sh -c 'if [ -f "$1" ]; then head -c 32 "$1"; fi; rm -rf "$1"' sh "$c/servidor/pedido" 2>/dev/null | tr -cd 'a-z')"
  [ -z "$p" ] || QUE="$p"
done
case "$QUE" in mirar|actualizar|reiniciar|automaticas) ;; *) exit 0 ;; esac
contar

case "$QUE" in
  mirar)
    if [ "$CON_APT" = 1 ] && ! timeout 300 "${APT[@]}" update -qq >"$REGISTRO" 2>&1; then
      contar; anotar bien "$(L "No pude consultar si hay actualizaciones nuevas: ¿hay internet?" "I couldn't check for new updates: is there internet?")"; exit 0
    fi
    contar; anotar bien ;;
  automaticas)
    [ "$CON_APT" = 1 ] || exit 0
    anotar trabajando "$(L "Activo las actualizaciones de seguridad automáticas" "Turning on automatic security updates")"
    { [ -x /usr/bin/unattended-upgrade ] || { "${APT[@]}" update -qq && "${APT[@]}" install -y unattended-upgrades; }; } >"$REGISTRO" 2>&1 \
      || fallo "$(L "No se pudieron activar. El detalle está en $REGISTRO" "They couldn't be turned on. Details in $REGISTRO")"
    printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' > "${HMI_SERVIDOR_AUTO:-/etc/apt/apt.conf.d/20auto-upgrades}"
    contar; anotar bien ;;
  actualizar)
    if [ "$CON_APT" = 1 ]; then
      AVANCE=2; anotar trabajando "$(L "Busco las actualizaciones" "Looking for updates")"
      # si un programa cambió su configuración de fábrica, queda la que hay en esta máquina
      { "${APT[@]}" update -qq >"$REGISTRO" 2>&1 && con_avance -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade --with-new-pkgs; } \
        || fallo "$(L "El sistema no se pudo actualizar. El detalle está en $REGISTRO" "The system couldn't be updated. Details in $REGISTRO")"
    fi
    if [ -f "$REPO/casa/.env" ]; then
      AVANCE=92; anotar trabajando "$(L "Renuevo los contenedores de tus aplicaciones" "Renewing your applications' containers")"
      como bash "$REPO/deploy/casa.sh" renovar >>"$REGISTRO" 2>&1 \
        || fallo "$(L "El sistema quedó al día, pero no se pudieron renovar los contenedores. El detalle está en $REGISTRO" "The system is up to date, but the containers couldn't be renewed. Details in $REGISTRO")"
    fi
    contar; anotar bien ;;
  reiniciar)
    anotar reiniciando; sync
    systemctl reboot ;;
esac
