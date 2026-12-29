# Donde corre cada aplicación publicada. La misma base que el taller (sandbox/Dockerfile): lo que anduvo en la vista previa
# anda acá. El código y los datos no van en la imagen: se montan en /app (solo lectura) y /data.
FROM nikolaik/python-nodejs:python3.13-nodejs22-slim
LABEL hmi.image=1
RUN for n in python3.13 python3; do [ -e /usr/bin/$n ] || ln -s /usr/local/bin/python3.13 /usr/bin/$n; done \
 && printf 'ignore-scripts=true\naudit=false\nfund=false\nupdate-notifier=false\n' > /usr/local/etc/npmrc
COPY reenvio.py /usr/local/bin/casa-reenvio
COPY datos.py /usr/local/bin/casa-datos
RUN chmod 755 /usr/local/bin/casa-reenvio /usr/local/bin/casa-datos
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 \
    HTTP_PROXY=http://proxy:3128 HTTPS_PROXY=http://proxy:3128 http_proxy=http://proxy:3128 https_proxy=http://proxy:3128 \
    NO_PROXY=localhost,127.0.0.1,proxy,postgres no_proxy=localhost,127.0.0.1,proxy,postgres \
    NODE_USE_ENV_PROXY=1 NODE_OPTIONS=--disable-warning=UNDICI-EHPA
WORKDIR /app
