#!/usr/bin/env bash
# 只构建并核验，不登记摘要、不上传；发布和只读演练使用同一入口。
set -euo pipefail
tag=${1:?release tag required}
out=${2:?new absolute output directory required}
[[ "$out" == /* ]]
epoch=$(python3 scripts/release_receipt.py "$tag" --epoch)
python=${BOSS_RELEASE_PYTHON:-3.11.15}
mkdir "$out"
src=$(mktemp -d)
trap 'rm -rf "$src"' EXIT
git archive HEAD | tar -x -C "$src"
constraints="$src/release-receipts/$tag.constraints"
python3 -c 'import os, stat, sys; path = sys.argv[1]; sys.exit(0 if stat.S_ISREG(os.lstat(path).st_mode) else "build constraints are not a regular file")' "$constraints"
SOURCE_DATE_EPOCH="$epoch" uv build --python "$python" --build-constraints "$constraints" \
  --no-create-gitignore --wheel --sdist --out-dir "$out" "$src"
python3 scripts/release_receipt.py "$tag" --artifacts "$out"
