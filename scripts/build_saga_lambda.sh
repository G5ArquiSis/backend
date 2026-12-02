#!/usr/bin/env bash
# Arma lo que `infra/live/saga.tf` empaqueta para la Lambda de las tareas de la saga:
#   infra/live/build/layer/python   dependencias de terceros (layer), ruedas de Lambda x86_64
#   infra/live/build/package        código: `app/` de master + el wrapper `saga_handler.py`
# Lo usan el CI (.github/workflows/infra.yml) y quien quiera probar el zip en local.
set -euo pipefail

raiz="$(cd "$(dirname "$0")/.." && pwd)"
build="$raiz/infra/live/build"

rm -rf "$build/layer" "$build/package"
mkdir -p "$build/layer/python" "$build/package"

python3 -m pip install -r "$raiz/infra/live/saga-layer-requirements.txt" \
  -t "$build/layer/python" --upgrade \
  --only-binary=:all: --platform manylinux2014_x86_64 \
  --python-version 3.12 --implementation cp

# Solo el paquete `app`: `app.saga.lambda_handler` no importa sqlalchemy ni fastapi (lo vigila
# master/tests/test_saga_lambda_imports.py), así que las migraciones y los routers sobran.
cp -r "$raiz/master/app" "$build/package/app"
rm -rf "$build/package/app/migrations" "$build/package/app/routers"
cp "$raiz/infra/live/lambda/saga_handler.py" "$build/package/saga_handler.py"
find "$build/package" "$build/layer" -name __pycache__ -type d -prune -exec rm -rf {} +
echo "Listo: $build/layer y $build/package"
