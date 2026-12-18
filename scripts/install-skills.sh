#!/usr/bin/env bash
# Instala en Hermes las skills de este repo (hermes/skills/*), con la ruta del comando `equipo` de
# esta instalación. Volver a correrlo actualiza la copia instalada.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
DEST="${HERMES_HOME:-$HOME/.hermes}/skills"
EQUIPO="$ROOT/scripts/equipo"
EQUIPO="${EQUIPO/#$HOME/\~}"
for dir in "$ROOT"/hermes/skills/*/; do
  name="$(basename "$dir")"
  mkdir -p "$DEST/$name"
  sed "s#{{EQUIPO}}#$EQUIPO#g" "$dir/SKILL.md" > "$DEST/$name/SKILL.md"
  echo "skill $name → $DEST/$name"
done
