#!/bin/sh
# MODEL_HOSTS="192.168.1.20:11434 otra:8080" → reglas que los dejan pasar antes de cortar la red local.
set -e
: > /tmp/model.acl
i=0
for hp in $MODEL_HOSTS; do
  i=$((i + 1))
  echo "acl model${i}_host dst ${hp%:*}" >> /tmp/model.acl
  echo "acl model${i}_port port ${hp##*:}" >> /tmp/model.acl
  echo "http_access allow model${i}_host model${i}_port" >> /tmp/model.acl
done
awk '/^@MODEL_ACLS@$/ { while ((getline l < "/tmp/model.acl") > 0) print l; next } { print }' \
  /etc/squid/squid.conf.tmpl > /etc/squid/squid.conf
# Registro de accesos en /var/log/squid (squid no puede escribir en la salida del contenedor como su usuario);
# se rota cada hora y queda solo la última vuelta: `docker exec hmi-proxy tail /var/log/squid/access.log`.
(while sleep 3600; do squid -k rotate -f /etc/squid/squid.conf 2>/dev/null; done) &
exec squid -N -f /etc/squid/squid.conf
