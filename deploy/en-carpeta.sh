# Lo común de los programas que se usan a mano en la carpeta de un proyecto (syn-coder, opencode): en qué carpetas no, y cómo se corren.
# Quien lo incluye ya está en la carpeta de HMI, y dejó en AQUI la carpeta desde donde lo llamaron.
. deploy/lib.sh
[ -n "$IDIOMA" ] || case "${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}" in es*) ;; *) IDIOMA=en ;; esac
no() { echo "$1" >&2; exit 1; }
DONDE="$(cd "$AQUI" && pwd -P)"
CASA="$(readlink -f "$HOME")"
case "$CASA/" in "$DONDE"/*) no "$(L "Entrá primero a la carpeta de un proyecto: acá vería todos tus archivos." "Go into a project's folder first: here it would see all your files.")" ;; esac
case "$DONDE" in /|/etc*|/usr*|/bin*|/sbin*|/lib*|/boot*|/dev*|/proc*|/sys*|/run*|/var|/var/lib*|"$CASA"/.*) no "$(L "En esta carpeta no: es del sistema o tiene claves." "Not in this folder: it belongs to the system or holds keys.")" ;; esac
HMI="$(env_de HMI_HOME)"; HMI="$(readlink -f "${HMI:-/nada}" || echo /nada)"
case "$HMI/" in "$DONDE"/*) no "$(L "Entrá a un proyecto: acá están los datos y las claves de HMI." "Go into a project: HMI's data and keys are here.")" ;; esac
case "$DONDE/" in "$HMI"/equipo/*) ;; "$HMI"/*) no "$(L "En esta carpeta no: tiene datos de HMI. Tus proyectos están en $HMI/equipo/proyectos" "Not in this folder: it holds HMI's data. Your projects are in $HMI/equipo/proyectos")" ;; esac
case "$DONDE" in *:*) no "$(L "El nombre de la carpeta no puede llevar dos puntos." "The folder's name can't have a colon.")" ;; esac

# correr PROGRAMA ARGUMENTOS…   Lo que ve de más va en PASAR; las claves, por el entorno, para que no queden a la vista en la lista de procesos
PASAR=()
correr() {
  local tty=(); [ ! -t 0 ] || [ ! -t 1 ] || tty=(-t)
  exec docker run --rm --init -i "${tty[@]}" --network hmi-sandbox --cap-drop ALL --security-opt no-new-privileges \
    --memory "${MEMORIA:-2g}" --pids-limit 512 --user "$(id -u):$(id -g)" --label "hmi-$1=1" \
    -e TERM="${TERM:-xterm-256color}" "${PASAR[@]}" -v "$DONDE:$DONDE" -w "$DONDE" hmi-sandbox:1 "$@"
}
apagada() { no "$(L "HMI no está en marcha: ./hmictl arrancar" "HMI isn't running: ./hmictl start")"; }
