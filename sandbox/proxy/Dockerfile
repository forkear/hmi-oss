# Única salida a la red de los contenedores del equipo (que están en una red interna, sin ruta propia).
# Deja ir a internet por HTTP/HTTPS, pero NO a la red local ni a esta máquina, salvo a los servidores de
# modelos de MODEL_HOSTS (host:puerto, separados por espacios). Así un paquete con malware no puede
# llegar a la HMI, al router ni a otros equipos de la casa.
FROM alpine:3.21
RUN apk add --no-cache squid
COPY squid.conf.tmpl /etc/squid/squid.conf.tmpl
COPY entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh
EXPOSE 3128
ENTRYPOINT ["/entrypoint.sh"]
