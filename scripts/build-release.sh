#!/usr/bin/env bash
set -euo pipefail

revision=${1:?Git revision required}
output=${2:?Output directory required}
mkdir -p "$output/wheels" "$output/src"

git archive "$revision" -- main.py requirements.txt alembic.ini commands events migrations models services tasks ui utils | tar -xf - -C "$output/src"
python -m pip download --only-binary=:all: --dest "$output/wheels" -r "$output/src/requirements.txt"

# Keep the wheel set's fingerprint stable between builds with identical wheel files.
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --mode=go-w -cf - -C "$output" src |
    gzip -n > "$output/bot.tar.gz"
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner --mode=go-w -cf - -C "$output/wheels" . |
    gzip -n > "$output/wheels.tar.gz"
(
    cd "$output"
    sha256sum bot.tar.gz > bot.tar.gz.sha256
    sha256sum wheels.tar.gz | cut -d ' ' -f 1 > wheels.digest
)
