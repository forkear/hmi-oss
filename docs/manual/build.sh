#!/usr/bin/env bash
# Arma el documento técnico (docs/manual/HMI-documento-tecnico.pdf) a partir de src/*.html.
# Necesita Chromium (o Chrome) y las fuentes Cantarell y Noto Sans Mono (o DejaVu, de respaldo).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/HMI-documento-tecnico.pdf"
HTML="$HERE/manual.html"
# las partes, en orden; la tipografía de títulos sale de public/fonts del repo
cat "$HERE"/src/1-*.html "$HERE"/src/2-*.html "$HERE"/src/3-*.html \
  | sed 's#url("../../../public/fonts/#url("../../public/fonts/#' > "$HTML"
BROWSER="$(command -v chromium || command -v chromium-browser || command -v google-chrome || true)"
[ -n "$BROWSER" ] || { echo "Falta Chromium o Chrome." >&2; exit 1; }
"$BROWSER" --headless --no-sandbox --disable-gpu --no-pdf-header-footer --virtual-time-budget=5000 \
  --print-to-pdf="$OUT" "file://$HTML" 2>/dev/null
echo "listo: $OUT ($(pdfinfo "$OUT" 2>/dev/null | awk '/^Pages/ {print $2}') páginas)"
