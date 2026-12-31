# La casa: la Puerta y el Encargado (los dos servicios salen de esta imagen; ver compose.yaml)
FROM python:3.13-slim-trixie
LABEL hmi.image=1
RUN apt-get update && apt-get install -y --no-install-recommends docker-cli tini && rm -rf /var/lib/apt/lists/*
WORKDIR /opt
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY __init__.py ficha.py maquina.py medir.py mirar.py encargado.py puerta.py vinculo.py casa/
RUN chmod -R a+rX /opt/casa
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["/usr/bin/tini", "--", "python", "-m"]
CMD ["casa.puerta"]
