#!/usr/bin/env bash
set -euo pipefail

revision=${1:?Git revision required}
output=${2:?Output directory required}
mkdir -p "$output/wheels" "$output/src"

git archive "$revision" -- main.py requirements.txt alembic.ini commands events migrations models services tasks ui utils | tar -xf - -C "$output/src"
python -m pip download --only-binary=:all: --dest "$output/wheels" -r "$output/src/requirements.txt"

tar -czf "$output/bot.tar.gz" -C "$output" src wheels
(cd "$output" && sha256sum bot.tar.gz > bot.tar.gz.sha256)
