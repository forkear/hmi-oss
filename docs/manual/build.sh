#!/usr/bin/env bash
# Arma el documento técnico en los dos idiomas (HMI-documento-tecnico.pdf y HMI-technical-document.pdf)
# a partir de src/*.html; los textos en inglés están en src/en.json (ver traducir.py).
# Necesita Chromium (o Chrome), Python y las fuentes Cantarell y Noto Sans Mono (o DejaVu, de respaldo).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BROWSER="$(command -v chromium || command -v chromium-browser || command -v google-chrome || true)"
[ -n "$BROWSER" ] || { echo "Falta Chromium o Chrome." >&2; exit 1; }
# las partes, en orden; la tipografía de títulos sale de public/fonts del repo
cat "$HERE"/src/1-*.html "$HERE"/src/2-*.html "$HERE"/src/3-*.html \
  | sed 's#url("../../../public/fonts/#url("../../public/fonts/#' > "$HERE/manual.html"
python3 "$HERE/traducir.py" en < "$HERE/manual.html" > "$HERE/manual.en.html"
pdf() {
  "$BROWSER" --headless --no-sandbox --disable-gpu --no-pdf-header-footer --virtual-time-budget=5000 \
    --print-to-pdf="$HERE/$2" "file://$HERE/$1" 2>/dev/null
  echo "listo: $HERE/$2 ($(pdfinfo "$HERE/$2" 2>/dev/null | awk '/^Pages/ {print $2}') páginas)"
}
pdf manual.html HMI-documento-tecnico.pdf
pdf manual.en.html HMI-technical-document.pdf
