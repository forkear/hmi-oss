#!/usr/bin/env bash
# Copia Three.js a public/vendor/three/ para el panel "Memoria" (public/js/memory.js).
# La HMI sirve todo localmente: esto se corre a mano solo para actualizar Three.js (necesita internet).
# Baja el paquete oficial de npm, verifica su firma (integrity sha512) y copia los módulos ES.
#   scripts/build-three.sh [versión]      (por defecto la que está en public/vendor/three/VERSION)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/public/vendor/three"
VERSION="${1:-$(cat "$OUT/VERSION" 2>/dev/null || echo 0.187.0)}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

meta="$(curl -fsS "https://registry.npmjs.org/three/$VERSION")"
tarball="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["dist"]["tarball"])' <<<"$meta")"
integrity="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["dist"]["integrity"])' <<<"$meta")"
curl -fsS -o "$WORK/three.tgz" "$tarball"
got="sha512-$(openssl dgst -sha512 -binary "$WORK/three.tgz" | base64 -w0)"
[[ "$got" == "$integrity" ]] || { echo "three.tgz no coincide con la firma de npm" >&2; exit 1; }
tar -xzf "$WORK/three.tgz" -C "$WORK" package/build/three.module.js package/build/three.core.js \
  package/examples/jsm/controls/OrbitControls.js package/LICENSE

mkdir -p "$OUT"
cp "$WORK/package/build/three.module.js" "$WORK/package/build/three.core.js" "$WORK/package/LICENSE" "$OUT/"
# OrbitControls importa 'three' (bare import): sin import map (la CSP no permite scripts inline),
# se apunta al archivo local.
sed "s#from 'three';#from './three.module.js';#" "$WORK/package/examples/jsm/controls/OrbitControls.js" > "$OUT/OrbitControls.js"
echo "$VERSION" > "$OUT/VERSION"
ls -la "$OUT"
