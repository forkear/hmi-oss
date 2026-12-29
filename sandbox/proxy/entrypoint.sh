#!/bin/sh
# Los servidores de modelos (host:puerto) que se dejan pasar antes de cortar la red local:
#   MODEL_HOSTS                 los que había al instalar
#   /servidores/modelos         los que se suman después desde la app (los escribe HMI, uno por renglón; acá, solo lectura)
# Si ese archivo cambia, squid relee su configuración sin cortar lo que está en curso.
set -e
LISTA="${LISTA:-/servidores/modelos}"; CONF=/etc/squid/squid.conf
armar() {
  : > /tmp/model.acl
  i=0
  for hp in $( { printf '%s\n' $MODEL_HOSTS; head -c 8000 "$LISTA" 2>/dev/null || true; } | grep -xE '[A-Za-z0-9][A-Za-z0-9._-]*:[0-9]{1,5}' | sort -u); do
    i=$((i + 1))
    echo "acl model${i}_host dst ${hp%:*}" >> /tmp/model.acl
    echo "acl model${i}_port port ${hp##*:}" >> /tmp/model.acl
    echo "http_access allow model${i}_host model${i}_port" >> /tmp/model.acl
  done
  awk '/^@MODEL_ACLS@$/ { while ((getline l < "/tmp/model.acl") > 0) print l; next } { print }' \
    /etc/squid/squid.conf.tmpl > "$CONF.nueva"
  # con una configuración que no entiende, squid se cierra: antes de ponerla se comprueba
  squid -k parse -f "$CONF.nueva" >/dev/null 2>&1 || return 1
  mv "$CONF.nueva" "$CONF"
}
armar
# Registro de accesos en /var/log/squid (squid no puede escribir en la salida del contenedor como su usuario);
# se rota cada hora y queda solo la última vuelta: `docker exec hmi-proxy tail /var/log/squid/access.log`.
(while sleep 3600; do kill -USR1 1; done) &
( antes="$(cksum "$LISTA" 2>/dev/null || true)"
  while sleep 3; do
    ahora="$(cksum "$LISTA" 2>/dev/null || true)"
    if [ "$ahora" != "$antes" ]; then antes="$ahora"; armar && kill -HUP 1; fi
  done ) &
exec squid -N -f "$CONF"
