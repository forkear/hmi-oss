#!/usr/bin/env bash
# Crea una CA local (una sola vez) y un certificado de servidor firmado por ella.
# Uso: scripts/make-certs.sh nombre DNS:host1,IP:1.2.3.4,...
# La CA (certs/ca.crt) es la que se instala en el teléfono / PC una vez.
# Está restringida a .lan/.local/localhost e IPs privadas: aunque se filtre su clave,
# no sirve para falsificar otros sitios.
set -euo pipefail
cd "$(dirname "$0")/.."
# Con un solo nombre de afuera (por ejemplo «miservidor», sin .lan) los navegadores rechazan el certificado entero.
NAME=${1:?nombre}
SAN=${2:?SANs, ej. DNS:miservidor.lan,IP:192.168.1.10}
mkdir -p certs && chmod 700 certs
if [[ ! -f certs/ca.key ]]; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 \
    -keyout certs/ca.key -out certs/ca.crt -subj "/O=HMI/CN=HMI CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -addext "nameConstraints=critical,permitted;DNS:lan,permitted;DNS:local,permitted;DNS:localhost,permitted;IP:192.168.0.0/255.255.0.0,permitted;IP:10.0.0.0/255.0.0.0,permitted;IP:127.0.0.0/255.0.0.0"
  chmod 600 certs/ca.key
fi
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -keyout "certs/$NAME.key" -out "certs/$NAME.csr" -subj "/O=HMI/CN=$NAME"
# iOS exige <= 825 días, SAN y extendedKeyUsage serverAuth.
openssl x509 -req -in "certs/$NAME.csr" -CA certs/ca.crt -CAkey certs/ca.key -CAcreateserial \
  -days 800 -out "certs/$NAME.crt" -extfile <(printf "subjectAltName=%s\nbasicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n" "$SAN")
rm -f "certs/$NAME.csr"
chmod 600 "certs/$NAME.key"
openssl verify -CAfile certs/ca.crt "certs/$NAME.crt"
cat certs/ca.crt >> "certs/$NAME.crt"          # la cadena completa: así nginx y HMI saben cuál es la autoridad
openssl x509 -in "certs/$NAME.crt" -noout -subject -ext subjectAltName
