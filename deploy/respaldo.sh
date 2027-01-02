#!/usr/bin/env bash
# Respaldos de la HMI. Se usa por ./hmictl:   respaldar · respaldos · restaurar NOMBRE
#
# Hay dos tipos:
#   completo   (./hmictl respaldar) todo HMI_HOME, menos lo que se vuelve a bajar solo: voces, librerías y cachés
#   rápido     (al actualizar) solo lo que una versión nueva puede romper: data, hermes, certificados y configuración, y
#              la base de OpenCode si cambia su versión. Al restaurarlo, los proyectos quedan como están ahora.
# Cada respaldo es una carpeta en HMI_RESPALDOS (por defecto, al lado de HMI_HOME: ~/hmi-respaldos) con:
#   datos.tar.zst     los archivos (.gz si la máquina no tiene zstd, que es unas diez veces más rápido)
#   postgres.sql.gz   las bases de los proyectos
#   env · info        la configuración de la instalación y de qué versión es
# Tienen claves: la carpeta queda solo para tu usuario. Los automáticos (al actualizar) se guardan los 3 últimos;
# los que hacés vos no se borran nunca, y el último completo tampoco.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
DC=(docker compose -f deploy/compose.yaml --env-file deploy/.env)
falla() { printf '%s✗ %s%s\n' "$M" "$1" "$O" >&2; exit 1; }
paso()  { printf '%s▸ %s%s\n' "$C" "$1" "$O"; }
CASA="$(env_de HMI_HOME)"
[ -n "$CASA" ] && [ -d "$CASA/data" ] || falla "$(L "no encuentro los datos de la HMI" "I can't find the HMI's data")"
RESP="${HMI_RESPALDOS:-$(env_de HMI_RESPALDOS)}"; RESP="${RESP:-$CASA-respaldos}"
SIN=(--exclude=./.cache --exclude=./respaldos --exclude=./actualizador --exclude=./modelo --exclude=./voices
     --exclude=./sandbox/cache --exclude=./sandbox/opencode-cache --exclude=./sandbox/scratch
     --exclude=./copias/estado --exclude=./copias/pedido --exclude=./copias/clave-pedido --exclude='./copias/*.json'
     --exclude='./equipo/*/.venv' --exclude='./equipo/*/node_modules')
GUARDAR=3

comprimir() { if command -v zstd >/dev/null 2>&1; then zstd -q -T0 -3; else gzip; fi; }
abrir() {     # el contenido de un .zst o .gz
  case "$1" in
    *.zst) command -v zstd >/dev/null 2>&1 || falla "$(L "para abrir este respaldo hace falta zstd: instalalo (sudo apt install zstd) y probá de nuevo" "zstd is needed to open this backup: install it (sudo apt install zstd) and try again")"
           zstd -q -dc "$1" ;;
    *) gzip -dc "$1" ;;
  esac
}
archivo_de() { local f; for f in "$1/datos.tar.zst" "$1/datos.tar.gz"; do [ ! -f "$f" ] || { echo "$f"; return 0; }; done; return 1; }
es_rapido()  { grep -qx 'tipo=rapido' "$1/info" 2>/dev/null; }
ultimo_completo() {
  local d
  while IFS= read -r d; do
    if [ -f "$d/info" ] && ! es_rapido "$d"; then echo "$d"; return 0; fi
  done < <(ls -1d "$RESP"/hmi-* 2>/dev/null | sort -r)
}
# ¿la versión nueva trae otro OpenCode? Puede cambiar el formato de su base. Si no se sabe, se guarda.
cambia_opencode() {
  local antes; antes="$(git show "$(env_de HMI_COMMIT):deploy/versions" 2>/dev/null | sed -n 's/^OPENCODE_VERSION=//p' | tail -1 || true)"
  [ -z "$antes" ] || [ "$antes" != "$(version_de OPENCODE_VERSION)" ]
}
# Lo que entra en el rápido, en QUE. Se nombra lo que NO va: una carpeta nueva de la HMI entra sola.
elegir_rapido() {
  local x
  QUE=()
  while IFS= read -r x; do
    case "$x" in ./equipo|./saber|./voices|./sandbox|./.cache|./respaldos|./actualizador|./modelo|./importar) ;; *) QUE+=("$x") ;; esac
  done < <(cd "$CASA" && find . -mindepth 1 -maxdepth 1)
  while IFS= read -r x; do QUE+=("$x"); done < <(cd "$CASA" && find ./sandbox -mindepth 1 -maxdepth 1 -type f 2>/dev/null)     # la clave de Postgres
  if [ -d "$CASA/sandbox/opencode" ] && cambia_opencode; then QUE+=(./sandbox/opencode); fi
}
# Para que la app avise en Sistema si hace mucho que no hay uno completo (0 = nunca)
anotar_completo() {
  local d u t; d="$CASA/actualizador"; u="$(ultimo_completo)"
  [ ! -L "$d" ] && mkdir -p "$d" 2>/dev/null && [ -d "$d" ] || return 0
  t="$(mktemp "$d/.completo.XXXXXX")" || return 0
  { [ -n "$u" ] && sed -n 's/^fecha=//p' "$u/info" || echo 0; } > "$t"
  chmod 644 "$t"; mv -fT "$t" "$d/completo" 2>/dev/null || mv -f "$t" "$d/completo" 2>/dev/null || rm -f "$t"
}

postgres_listo() {
  "${DC[@]}" up -d postgres >/dev/null 2>&1 || return 1
  local i; for i in $(seq 1 30); do docker exec hmi-postgres pg_isready -q -U postgres 2>/dev/null && return 0; sleep 1; done
  return 1
}
tamano() { du -sh "$1" 2>/dev/null | cut -f1; }

crear() {
  local tipo="${1:-}" hace libre empezo=$SECONDS clase=completo f
  QUE=(.)
  if [ "$tipo" = -auto ]; then clase=rapido; elegir_rapido; fi
  sin_tareas
  umask 077; mkdir -p "$RESP"; chmod 700 "$RESP"
  rm -rf "$RESP"/.parcial-*
  hace="$(cd "$CASA" && du -sk "${QUE[@]}" | awk '{n+=$1} END{print n}')"; libre="$(df -Pk "$RESP" | awk 'NR==2{print $4}')"
  [ "$libre" -gt "$hace" ] || falla "$(L "no hay lugar para el respaldo: hacen falta $((hace / 1024)) MB y hay $((libre / 1024))" "not enough space for the backup: $((hace / 1024)) MB needed, $((libre / 1024)) free")"
  nombre="hmi-$(date +%Y%m%d-%H%M%S)$tipo"; tmp="$RESP/.parcial-$nombre"; mkdir "$tmp"
  estaba="$("${DC[@]}" ps -q --status running hmi 2>/dev/null || true)"
  paso "$(L "Paro la HMI un momento, para que no cambie nada mientras se copia" "Stopping HMI for a moment, so nothing changes while copying")"
  # pase lo que pase, vuelve a quedar como estaba
  seguir_andando() { rm -rf "$tmp"; [ -z "$estaba" ] || "${DC[@]}" up -d >/dev/null 2>&1 || true; }
  trap seguir_andando EXIT
  "${DC[@]}" stop hmi hermes >/dev/null 2>&1 || true
  if [ "$clase" = rapido ]; then paso "$(L "Guardo los datos de la HMI (tus proyectos no se tocan)" "Saving HMI's data (your projects aren't touched)")"
  else paso "$(L "Guardo tus datos y tus proyectos" "Saving your data and your projects")"; fi
  postgres_listo || falla "$(L "la base de datos de los proyectos no responde: no hay respaldo" "the projects' database isn't responding: no backup was made")"
  docker exec hmi-postgres pg_dumpall -U postgres --clean --if-exists | gzip > "$tmp/postgres.sql.gz"
  f="$tmp/datos.tar.gz"; ! command -v zstd >/dev/null 2>&1 || f="$tmp/datos.tar.zst"
  tar -cf - "${SIN[@]}" -C "$CASA" "${QUE[@]}" | comprimir > "$f"
  cp deploy/.env "$tmp/env"
  { echo "carpeta=$CASA"; echo "tipo=$clase"; echo "version=$(cat VERSION 2>/dev/null)"; echo "commit=$(env_de HMI_COMMIT)"; echo "fecha=$(date +%s)"; } > "$tmp/info"
  # un respaldo que no se puede leer no es un respaldo
  gzip -t "$tmp/postgres.sql.gz" && abrir "$f" | tar -tf - ./data ./hermes >/dev/null || falla "$(L "la copia salió dañada" "the copy came out damaged")"
  mv "$tmp" "$RESP/$nombre"
  [ "${HMI_DEJAR_PARADA:-}" != 1 ] || estaba=""
  trap - EXIT; seguir_andando
  # los automáticos viejos, menos el último completo
  local completo; completo="$(ultimo_completo)"
  ls -1d "$RESP"/hmi-*-auto 2>/dev/null | sort -r | tail -n "+$((GUARDAR + 1))" | while read -r v; do [ "$v" = "$completo" ] || rm -rf "$v"; done || true
  anotar_completo
  printf '%s✓%s %s (%s)\n' "$C" "$O" "$RESP/$nombre" "$(tamano "$RESP/$nombre"), $(duracion $((SECONDS - empezo)))"
  [ -z "${HMI_NOMBRE_EN:-}" ] || echo "$nombre" > "$HMI_NOMBRE_EN"
}

listar() {
  local d n=0
  for d in "$RESP"/hmi-*; do
    [ -f "$d/info" ] || continue
    n=$((n + 1))
    printf '   %s%s%s  %s  v%s%s\n' "$C" "$(basename "$d")" "$O" "$(tamano "$d")" "$(sed -n 's/^version=//p' "$d/info")" \
      "$(if es_rapido "$d"; then L "  (al actualizar, sin los proyectos)" "  (on update, without the projects)"; else L "  (completo)" "  (full)"; fi)"
  done
  [ "$n" -gt 0 ] || echo "   $(L "Todavía no hay respaldos: ./hmictl respaldar" "No backups yet: ./hmictl backup")"
}

restaurar() {
  local nombre="${1:-}" d nueva vieja de imagen puesta r f rapido=""
  [[ "$nombre" =~ ^hmi-[0-9]{8}-[0-9]{6}(-auto|-copia)?$ ]] && f="$(archivo_de "$RESP/$nombre")" || { echo "$(L "Uso: ./hmictl restaurar NOMBRE. Los que hay:" "Usage: ./hmictl restore NAME. Available:")" >&2; listar >&2; exit 2; }
  d="$RESP/$nombre"; de="$(sed -n 's/^carpeta=//p' "$d/info")"
  [ "$de" = "$CASA" ] || falla "$(L "ese respaldo es de $de y la HMI está en $CASA: instalala en esa misma carpeta (./instalar --carpeta $de)" "that backup is from $de and HMI is in $CASA: install it in that same folder (./install --folder $de)")"
  ! es_rapido "$d" || rapido=1
  if [ "${HMI_SI:-}" != 1 ]; then
    echo "$(L "La HMI vuelve a como estaba en $nombre. Lo de ahora no se borra: queda en una carpeta al lado." "HMI goes back to how it was in $nombre. What's there now isn't deleted: it's kept in a folder next to it.")"
    [ -z "$rapido" ] || echo "$(L "Es una copia rápida: tus proyectos y sus bases de datos quedan como están ahora." "It is a quick copy: your projects and their databases stay as they are now.")"
    read -r -p "$(L "¿Sigo? [s/N] " "Continue? [y/N] ")" r </dev/tty; [[ "$r" =~ ^[sSyY] ]] || exit 1
    sin_tareas
  fi
  # primero se abre todo en una carpeta aparte: si algo falla, no se tocó nada
  nueva="$(dirname "$CASA")/.$(basename "$CASA").restaurando"; vieja="$CASA-antes-$(date +%Y%m%d-%H%M%S)"
  rm -rf "$nueva"; mkdir -m 700 "$nueva"
  paso "$(L "Abro el respaldo" "Opening the backup")"
  abrir "$f" | tar -xf - -C "$nueva" && [ -d "$nueva/data" ] && [ -d "$nueva/hermes" ] || { rm -rf "$nueva"; falla "$(L "el respaldo está incompleto: no toqué nada" "the backup is incomplete: nothing was touched")"; }
  paso "$(L "Cambio los datos" "Switching the data")"
  "${DC[@]}" stop hmi hermes >/dev/null 2>&1 || true
  mv "$CASA" "$vieja"; mv "$nueva" "$CASA"
  chmod 700 "$CASA"                       # el respaldo trae los permisos de entonces
  local siguen=(.cache voices sandbox/cache sandbox/opencode-cache actualizador modelo)     # lo que no está en la copia sigue siendo lo de ahora
  if [ -n "$rapido" ]; then
    siguen=(); while IFS= read -r r; do siguen+=("$r"); done < <(cd "$vieja" && find . -mindepth 1 -maxdepth 1; cd "$vieja" && find ./sandbox -mindepth 1 -maxdepth 1 2>/dev/null)
  fi
  for r in "${siguen[@]}"; do [ ! -e "$vieja/$r" ] || [ -e "$CASA/$r" ] || { mkdir -p "$(dirname "$CASA/$r")"; mv "$vieja/$r" "$CASA/$r"; }; done
  mkdir -p "$CASA/importar" "$CASA/sandbox/proxy"
  imagen="${HMI_VOLVER_IMAGEN:-$(env_de HMI_IMAGE)}"
  puesta="$([ -n "${HMI_VOLVER_IMAGEN:-}" ] || env_de HMI_COMMIT)"      # se cambian los datos, no el programa
  if [ "${HMI_MI_ENV:-}" != 1 ]; then        # desde otro disco (copias.sh) puede venir de otra máquina: ahí queda la configuración de esta
    cp "$d/env" deploy/.env; chmod 600 deploy/.env; poner_env HMI_IMAGE "$imagen"
    [ -z "$puesta" ] || poner_env HMI_COMMIT "$puesta"
  fi
  # la carpeta es otra (la de antes cambió de nombre): los contenedores tienen que volver a montarla
  "${DC[@]}" up -d --force-recreate postgres >/dev/null 2>&1 || true
  if [ -n "$rapido" ]; then :          # las bases de los proyectos siguen con su código (la copia está en el respaldo)
  elif postgres_listo; then gunzip -c "$d/postgres.sql.gz" | docker exec -i hmi-postgres psql -q -U postgres -d postgres >/dev/null 2>&1 || true
  else printf '%s! %s%s\n' "$G" "$(L "no pude restaurar las bases de los proyectos (Postgres no responde)" "couldn't restore the projects' databases (Postgres isn't responding)")" "$O"; fi
  "${DC[@]}" up -d --force-recreate >/dev/null 2>&1 || true
  sana || falla "$(L "restaurado, pero la HMI no responde: ./hmictl doctor. Lo de antes está en $vieja" "restored, but HMI isn't responding: ./hmictl doctor. What was there is in $vieja")"
  printf '%s✓%s %s\n' "$C" "$O" "$(L "Listo. Lo que había quedó en $vieja (borralo cuando no lo necesites)." "Done. What was there is in $vieja (delete it when you no longer need it).")"
}

case "${1:-}" in
  crear) crear "${2:-}" ;;
  listar) listar ;;
  anotar) anotar_completo ;;
  restaurar) restaurar "${2:-}" ;;
  *) echo "deploy/respaldo.sh crear | listar | restaurar NOMBRE" >&2; exit 2 ;;
esac
