#!/usr/bin/env bash
# Sube los commits de una acción a su rama. Si otra acción ha subido algo mientras tanto
# (p. ej. «contenido» y «horarios» a la vez), trae lo último y lo vuelve a intentar, hasta 5 veces.
# Uso: bash scripts/subir.sh            (con los commits ya hechos)
set -u
RAMA="${GITHUB_REF_NAME:-main}"
for i in 1 2 3 4 5; do
  if git push -q origin "HEAD:${RAMA}"; then echo "Subido (intento $i)"; exit 0; fi
  echo "La rama ha cambiado mientras tanto: trayendo lo último (intento $i)…"
  sleep $((i * 7))
  git pull --rebase --autostash -X theirs -q origin "${RAMA}" || { git rebase --abort 2>/dev/null; git pull --no-rebase --no-edit -X theirs -q origin "${RAMA}"; }
done
echo "No se ha podido subir tras 5 intentos"; exit 1
