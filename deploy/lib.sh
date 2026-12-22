# Funciones compartidas por construir.sh, hmictl e instalar (se cargan desde la carpeta de la HMI).
env_de()     { sed -n "s/^$1=//p" deploy/.env 2>/dev/null | tail -1; }
version_de() { sed -n "s/^$1=//p" deploy/versions | tail -1; }
poner_env()  {
  local t; t="$(mktemp deploy/.env.XXXXXX)"; chmod 600 "$t"
  { grep -v "^$1=" deploy/.env 2>/dev/null || true; [ -z "$2" ] || echo "$1=$2"; } > "$t" && mv "$t" deploy/.env
}
mas_nueva()  { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "${1#v}" "${2#v}" | sort -t. -k1,1n -k2,2n -k3,3n | tail -1)" = "${1#v}" ]; }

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
