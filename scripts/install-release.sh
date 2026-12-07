#!/usr/bin/env bash
set -euo pipefail
umask 022

revision=${1:?Git commit SHA required}
archive=${2:?Release archive required}
[[ $revision =~ ^[0-9a-f]{40}$ ]]

root=/opt/primateking
release_dir="$root/releases/$revision"
release_link="$root/current"
service=botdis.service

exec 9>"$root/.deploy.lock"
flock -x 9
[[ $(systemctl show "$service" --property=Type --value) == notify ]]
[[ $(systemctl show "$service" --property=ExecStart --value) == *"$release_link/.venv/bin/python"* ]]

previous=$(readlink "$release_link" || true)
if [[ ! -f $release_dir/.installed ]]; then
    # The venv is built at its final path because its launchers embed absolute paths.
    mkdir -p "$release_dir"
    tar -xzf "$archive" -C "$release_dir" --no-same-owner --no-same-permissions
    python3.12 -m venv "$release_dir/.venv"
    "$release_dir/.venv/bin/python" -m pip install --no-index --find-links "$release_dir/wheels" -r "$release_dir/src/requirements.txt"
    "$release_dir/.venv/bin/python" -m pip check
    touch "$release_dir/.installed"
fi

activate() {
    local link_dir
    link_dir=$(mktemp -d "$root/.activate.XXXXXXXX")
    ln -s "$1" "$link_dir/current"
    mv -Tf "$link_dir/current" "$release_link"
    rmdir "$link_dir"
}

activate "$release_dir"
if ! sudo -n /usr/bin/systemctl restart "$service"; then
    if [[ -n $previous ]]; then
        activate "$previous"
        sudo -n /usr/bin/systemctl restart "$service"
    else
        rm -- "$release_link"
    fi
    exit 1
fi
