#!/usr/bin/env bash
set -euo pipefail

out=$(realpath -m "$1")
if [[ -e "$out" ]]; then
  echo "Choose a new output directory: $out" >&2
  exit 1
fi
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
uv lock --check
uv build --no-sources --out-dir "$out"
uv run --no-project --python 3.14 python .github/scripts/check-release.py artifacts "$out"
uv export --locked --no-dev --no-emit-project --output-file "$scratch/runtime.txt" --quiet
smoke="$PWD/.github/scripts/smoke-cli.sh"

for package in "$out"/*.whl "$out"/*.tar.gz; do
  env_dir="$scratch/$(basename "$package").venv"
  uv venv --python 3.14 "$env_dir"
  uv pip install --python "$env_dir/bin/python" --require-hashes -r "$scratch/runtime.txt"
  uv pip install --python "$env_dir/bin/python" --no-deps "$package"
  uv pip check --python "$env_dir/bin/python"
  (cd "$scratch" && bash "$smoke" "$env_dir/bin")
done

(cd "$out" && sha256sum -- *.whl *.tar.gz > SHA256SUMS.txt && sha256sum -c SHA256SUMS.txt)
