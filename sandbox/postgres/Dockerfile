# El Postgres de HMI y el de Infra: el oficial, más PostGIS (mapas: puntos, recorridos, zonas, distancias) y pgvector (buscar por
# significado). Se compilan sobre la misma imagen oficial: con otra base cambiaría el orden de los textos y habría que rehacer los índices.
FROM postgres:17-alpine AS extensiones
ARG POSTGIS=3.7.0
ARG POSTGIS_SHA256=832bbf50f2b6f57fab053bc9676b3bfe641e5bf966cdcb28c7926f8d4b3c5e04
ARG PGVECTOR=0.8.7
ARG PGVECTOR_SHA256=cac0b10c360f05b2d521200105ba3697e773d4cd3731f5a915a7e37ebe0bea85
RUN apk add --no-cache build-base perl geos-dev proj-dev json-c-dev libxml2-dev protobuf-c-dev pcre2-dev gmp-dev
RUN set -e; mkdir /src; cd /src; \
    wget -qO vector.tgz "https://github.com/pgvector/pgvector/archive/refs/tags/v$PGVECTOR.tar.gz"; \
    echo "$PGVECTOR_SHA256  vector.tgz" | sha256sum -c -; tar xzf vector.tgz; cd "pgvector-$PGVECTOR"; \
    make -s -j"$(nproc)" with_llvm=no OPTFLAGS=""; make -s install with_llvm=no DESTDIR=/out
RUN set -e; cd /src; \
    wget -qO postgis.tgz "https://download.osgeo.org/postgis/source/postgis-$POSTGIS.tar.gz"; \
    echo "$POSTGIS_SHA256  postgis.tgz" | sha256sum -c -; tar xzf postgis.tgz; cd "postgis-$POSTGIS"; \
    ./configure --quiet --without-raster --without-topology --without-sfcgal --without-address-standardizer --without-tiger --without-gui --disable-nls; \
    make -s -j"$(nproc)" with_llvm=no; make -s install with_llvm=no DESTDIR=/out
# «trusted»: cada aplicación las prende en SU base sin ser administradora (como ya pasa con pg_trgm o pgcrypto)
RUN set -e; cd /out/usr/local/share/postgresql/extension; \
    for x in postgis vector; do printf '\ntrusted = true\n' >> $x.control; done; \
    find /out -name '*.a' -delete; rm -rf /out/usr/local/include /out/usr/local/share/doc /out/usr/local/share/man

FROM postgres:17-alpine
LABEL hmi.image=1
RUN apk add --no-cache geos proj json-c libxml2 protobuf-c pcre2 gmp
COPY --from=extensiones /out/ /
