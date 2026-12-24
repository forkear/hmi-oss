#!/usr/bin/env bash
# Respaldos de la HMI. Se usa por ./hmictl:   respaldar · respaldos · restaurar NOMBRE
#
# Cada respaldo es una carpeta en HMI_RESPALDOS (por defecto, al lado de HMI_HOME: ~/hmi-respaldos) con:
#   datos.tar.gz      HMI_HOME completa, menos lo que se vuelve a bajar solo (cachés)
#   postgres.sql.gz   las bases de los proyectos
#   env · info        la configuración de la instalación y de qué versión es
# Tienen claves: la carpeta queda solo para tu usuario. Los automáticos (al actualizar) se guardan los 3 últimos;
# los que hacés vos no se borran nunca.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
DC=(docker compose -f deploy/compose.yaml --env-file deploy/.env)
falla() { printf '%s✗ %s%s\n' "$M" "$1" "$O" >&2; exit 1; }
paso()  { printf '%s▸ %s%s\n' "$C" "$1" "$O"; }
CASA="$(env_de HMI_HOME)"
[ -n "$CASA" ] && [ -d "$CASA/data" ] || falla "$(L "no encuentro los datos de la HMI" "I can't find the HMI's data")"
RESP="${HMI_RESPALDOS:-$(env_de HMI_RESPALDOS)}"; RESP="${RESP:-$CASA-respaldos}"
SIN=(--exclude=./.cache --exclude=./sandbox/cache --exclude=./respaldos --exclude=./actualizador)
GUARDAR=3

postgres_listo() {
  "${DC[@]}" up -d postgres >/dev/null 2>&1 || return 1
  local i; for i in $(seq 1 30); do docker exec hmi-postgres pg_isready -q -U postgres 2>/dev/null && return 0; sleep 1; done
  return 1
}
tamano() { du -sh "$1" 2>/dev/null | cut -f1; }

crear() {
  local tipo="${1:-}" hace libre
  sin_tareas
  umask 077; mkdir -p "$RESP"; chmod 700 "$RESP"
  rm -rf "$RESP"/.parcial-*
  hace="$(du -sk "$CASA" | cut -f1)"; libre="$(df -Pk "$RESP" | awk 'NR==2{print $4}')"
  [ "$libre" -gt "$hace" ] || falla "$(L "no hay lugar para el respaldo: hacen falta $((hace / 1024)) MB y hay $((libre / 1024))" "not enough space for the backup: $((hace / 1024)) MB needed, $((libre / 1024)) free")"
  nombre="hmi-$(date +%Y%m%d-%H%M%S)$tipo"; tmp="$RESP/.parcial-$nombre"; mkdir "$tmp"
  estaba="$("${DC[@]}" ps -q --status running hmi 2>/dev/null || true)"
  paso "$(L "Paro la HMI un momento, para que no cambie nada mientras se copia" "Stopping HMI for a moment, so nothing changes while copying")"
  # pase lo que pase, vuelve a quedar como estaba
  seguir_andando() { rm -rf "$tmp"; [ -z "$estaba" ] || "${DC[@]}" up -d >/dev/null 2>&1 || true; }
  trap seguir_andando EXIT
  "${DC[@]}" stop hmi equipo hermes >/dev/null 2>&1 || true
  paso "$(L "Guardo tus datos" "Saving your data")"
  postgres_listo || falla "$(L "la base de datos de los proyectos no responde: no hay respaldo" "the projects' database isn't responding: no backup was made")"
  docker exec hmi-postgres pg_dumpall -U postgres --clean --if-exists | gzip > "$tmp/postgres.sql.gz"
  tar -czf "$tmp/datos.tar.gz" "${SIN[@]}" -C "$CASA" .
  cp deploy/.env "$tmp/env"
  { echo "carpeta=$CASA"; echo "version=$(cat VERSION 2>/dev/null)"; echo "commit=$(env_de HMI_COMMIT)"; echo "fecha=$(date +%s)"; } > "$tmp/info"
  # un respaldo que no se puede leer no es un respaldo
  gzip -t "$tmp/postgres.sql.gz" && tar -tzf "$tmp/datos.tar.gz" ./data >/dev/null || falla "$(L "la copia salió dañada" "the copy came out damaged")"
  mv "$tmp" "$RESP/$nombre"
  [ "${HMI_DEJAR_PARADA:-}" != 1 ] || estaba=""
  trap - EXIT; seguir_andando
  # los automáticos viejos
  ls -1d "$RESP"/hmi-*-auto 2>/dev/null | sort -r | tail -n "+$((GUARDAR + 1))" | while read -r v; do rm -rf "$v"; done || true
  printf '%s✓%s %s (%s)\n' "$C" "$O" "$RESP/$nombre" "$(tamano "$RESP/$nombre")"
  [ -z "${HMI_NOMBRE_EN:-}" ] || echo "$nombre" > "$HMI_NOMBRE_EN"
}

listar() {
  local d n=0
  for d in "$RESP"/hmi-*; do
    [ -f "$d/info" ] || continue
    n=$((n + 1))
    printf '   %s%s%s  %s  v%s%s\n' "$C" "$(basename "$d")" "$O" "$(tamano "$d")" "$(sed -n 's/^version=//p' "$d/info")" \
      "$(case "$d" in *-auto) L "  (al actualizar)" "  (on update)" ;; esac)"
  done
  [ "$n" -gt 0 ] || echo "   $(L "Todavía no hay respaldos: ./hmictl respaldar" "No backups yet: ./hmictl respaldar")"
}

restaurar() {
  local nombre="${1:-}" d nueva vieja de imagen puesta r
  [[ "$nombre" =~ ^hmi-[0-9]{8}-[0-9]{6}(-auto)?$ ]] && [ -f "$RESP/$nombre/datos.tar.gz" ] || { echo "$(L "Uso: ./hmictl restaurar NOMBRE. Los que hay:" "Usage: ./hmictl restaurar NAME. Available:")" >&2; listar >&2; exit 2; }
  d="$RESP/$nombre"; de="$(sed -n 's/^carpeta=//p' "$d/info")"
  [ "$de" = "$CASA" ] || falla "$(L "ese respaldo es de $de y la HMI está en $CASA: instalala en esa misma carpeta (./instalar --carpeta $de)" "that backup is from $de and HMI is in $CASA: install it in that same folder (./instalar --carpeta $de)")"
  if [ "${HMI_SI:-}" != 1 ]; then
    echo "$(L "La HMI vuelve a como estaba en $nombre. Lo de ahora no se borra: queda en una carpeta al lado." "HMI goes back to how it was in $nombre. What's there now isn't deleted: it's kept in a folder next to it.")"
    read -r -p "$(L "¿Sigo? [s/N] " "Continue? [y/N] ")" r </dev/tty; [[ "$r" =~ ^[sSyY] ]] || exit 1
    sin_tareas
  fi
  # primero se abre todo en una carpeta aparte: si algo falla, no se tocó nada
  nueva="$(dirname "$CASA")/.$(basename "$CASA").restaurando"; vieja="$CASA-antes-$(date +%Y%m%d-%H%M%S)"
  rm -rf "$nueva"; mkdir -m 700 "$nueva"
  paso "$(L "Abro el respaldo" "Opening the backup")"
  tar -xzf "$d/datos.tar.gz" -C "$nueva" && [ -d "$nueva/data" ] && [ -d "$nueva/hermes" ] || { rm -rf "$nueva"; falla "$(L "el respaldo está incompleto: no toqué nada" "the backup is incomplete: nothing was touched")"; }
  paso "$(L "Cambio los datos" "Switching the data")"
  "${DC[@]}" stop hmi equipo hermes >/dev/null 2>&1 || true
  mv "$CASA" "$vieja"; mv "$nueva" "$CASA"
  chmod 700 "$CASA"                       # el respaldo trae los permisos de entonces
  for r in .cache sandbox/cache actualizador; do [ ! -d "$vieja/$r" ] || [ -e "$CASA/$r" ] || { mkdir -p "$(dirname "$CASA/$r")"; mv "$vieja/$r" "$CASA/$r"; }; done
  mkdir -p "$CASA/importar"
  imagen="${HMI_VOLVER_IMAGEN:-$(env_de HMI_IMAGE)}"
  puesta="$([ -n "${HMI_VOLVER_IMAGEN:-}" ] || env_de HMI_COMMIT)"      # se cambian los datos, no el programa
  cp "$d/env" deploy/.env; chmod 600 deploy/.env; poner_env HMI_IMAGE "$imagen"
  [ -z "$puesta" ] || poner_env HMI_COMMIT "$puesta"
  # la carpeta es otra (la de antes cambió de nombre): los contenedores tienen que volver a montarla
  "${DC[@]}" up -d --force-recreate postgres >/dev/null 2>&1 || true
  if postgres_listo; then gunzip -c "$d/postgres.sql.gz" | docker exec -i hmi-postgres psql -q -U postgres -d postgres >/dev/null 2>&1 || true
  else printf '%s! %s%s\n' "$G" "$(L "no pude restaurar las bases de los proyectos (Postgres no responde)" "couldn't restore the projects' databases (Postgres isn't responding)")" "$O"; fi
  "${DC[@]}" up -d --force-recreate >/dev/null 2>&1 || true
  sana || falla "$(L "restaurado, pero la HMI no responde: ./hmictl doctor. Lo de antes está en $vieja" "restored, but HMI isn't responding: ./hmictl doctor. What was there is in $vieja")"
  printf '%s✓%s %s\n' "$C" "$O" "$(L "Listo. Lo que había quedó en $vieja (borralo cuando no lo necesites)." "Done. What was there is in $vieja (delete it when you no longer need it).")"
}

case "${1:-}" in
  crear) crear "${2:-}" ;;
  listar) listar ;;
  restaurar) restaurar "${2:-}" ;;
  *) echo "deploy/respaldo.sh crear | listar | restaurar NOMBRE" >&2; exit 2 ;;
esac
