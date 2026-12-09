#!/usr/bin/env bash
set -euo pipefail
umask 022

action=${1:?Deployment action required}
stage_id=${2:?Upload directory required}
[[ $stage_id =~ ^deploy-[0-9]+-[0-9]+$ ]]

root=${PRIMATEKING_DEPLOY_ROOT:-/opt/primateking}
release_link="$root/current"
incoming="$root/incoming"
stage="$incoming/$stage_id"
wheel_cache="$root/wheel-cache"
service=botdis.service

log() { printf '[%(%Y-%m-%dT%H:%M:%S%z)T] %s\n' -1 "$*" >&2 || true; }
is_revision() { [[ $1 =~ ^[0-9a-f]{40}$ ]]; }
is_digest() { [[ $1 =~ ^[0-9a-f]{64}$ ]]; }

exec 9>"$root/.deploy.lock"
if ! flock -w 15 -x 9; then
    log 'Timed out waiting for the VPS deploy lock.'
    exit 1
fi

clean_abandoned_uploads() {
    local stale
    while IFS= read -r -d '' stale; do
        [[ ${stale##*/} =~ ^deploy-[0-9]+-[0-9]+$ ]] || continue
        log "Removing abandoned upload ${stale##*/}."
        rm -rf -- "$stale"
    done < <(find "$incoming" -mindepth 1 -maxdepth 1 -type d -mmin +1440 -print0)
}

fetch_artifact() {
    local kind=$1 url=${PK_ARTIFACT_URL:?Artifact URL required} limit
    unset PK_ARTIFACT_URL
    [[ $url == https://* && $url != *[[:space:][:cntrl:]]* && $url != *\"* && $url != *\\* ]]
    case "$kind" in
        app) limit=80 ;;
        wheels) limit=420 ;;
        *) return 2 ;;
    esac
    log "Fetching $kind artifact (${limit}s limit)."
    printf 'url = "%s"\n' "$url" |
        curl --disable --config - --proto '=https' --fail --silent --show-error --connect-timeout 8 \
            --max-time "$limit" --speed-limit 2048 --speed-time 20 --output "$stage/artifact.zip" \
            --write-out 'Received %{size_download} bytes in %{time_total}s.\n' >&2
    python3.12 - "$kind" "$stage" <<'PY'
import sys
from pathlib import Path
from zipfile import ZipFile

kind, directory = sys.argv[1:]
expected = ("bot.tar.gz", "bot.tar.gz.sha256", "wheels.digest") if kind == "app" else ("wheels.tar.gz",)
with ZipFile(Path(directory) / "artifact.zip") as artifact:
    if sorted(artifact.namelist()) != sorted(expected):
        raise SystemExit("Unexpected files in the release artifact")
    artifact.extractall(directory)
PY
    rm -- "$stage/artifact.zip"
}

activate() {
    ln -s -- "$1" "$stage/next" && mv -Tf -- "$stage/next" "$release_link"
}

prune_releases_and_cache() {
    local candidate digest marker
    local -A keep=(["$release_dir"]=1) used=()
    if [[ -n $previous ]]; then
        keep["$previous"]=1
    fi
    # Keep the active release, the immediately previous release and up to three in total.
    while IFS= read -r candidate && ((${#keep[@]} < 3)); do
        is_revision "${candidate##*/}" && keep["$candidate"]=1
    done < <(find "$root/releases" -mindepth 2 -maxdepth 2 -name .deployed -type f -printf '%T@ %h\n' |
        sort -nr | cut -d ' ' -f 2-)
    for candidate in "$root/releases/"*; do
        [[ -d $candidate && ! -L $candidate ]] || continue
        is_revision "${candidate##*/}" || continue
        if [[ ! ${keep[$candidate]+yes} ]]; then
            log "Pruning release ${candidate##*/}."
            rm -rf -- "$candidate" || log "Could not remove $candidate."
        fi
    done
    # Any surviving release or staged deployment may still need its wheel set.
    for marker in "$root/releases/"*/.wheelset "$incoming/"*/.wheelset; do
        [[ -f $marker ]] || continue
        read -r digest < "$marker" && is_digest "$digest" && used["$digest"]=1
    done
    for candidate in "$wheel_cache/"*; do
        digest=${candidate##*/}
        [[ -d $candidate && ! -L $candidate ]] || continue
        is_digest "$digest" || continue
        if [[ ! ${used[$digest]+yes} ]]; then
            log "Pruning unused wheel set $digest."
            rm -rf -- "$candidate" || log "Could not remove $candidate."
        fi
    done
}

finish_install() {
    local status=$?
    trap - EXIT
    trap '' HUP INT PIPE TERM
    if [[ $pending_restart == yes && $(readlink "$release_link" || true) == "$release_dir" ]]; then
        if [[ -n $previous ]]; then
            log "Startup failed. Restoring ${previous##*/}."
            # Keep the migrated database when restarting the previous compatible code.
            if touch "$previous/.rollback" && activate "$previous" &&
                sudo -n /usr/bin/systemctl restart "$service" && systemctl is-active --quiet "$service"; then
                log "Rollback to ${previous##*/} is active."
            else
                log 'Rollback did not reach service readiness.'
            fi
        else
            log 'Startup failed on the first release. Removing the active link.'
            rm -f -- "$release_link" || true
        fi
    fi
    if [[ $status != 0 && $remove_failed == yes && $(readlink "$release_link" || true) != "$release_dir" ]]; then
        rm -rf -- "$release_dir" || log "Could not remove $release_dir."
    fi
    rm -rf -- "$stage" || log "Could not remove $stage."
    exit "$status"
}

case "$action" in
    prepare)
        mkdir -p -- "$incoming" "$wheel_cache"
        clean_abandoned_uploads
        mkdir -m 700 -- "$stage"
        exit 0
        ;;
    fetch)
        kind=${3:?Artifact type required}
        [[ -d $stage && ! -L $stage ]]
        fetch_artifact "$kind"
        if [[ $kind == app ]]; then
            read -r digest < "$stage/wheels.digest"
            is_digest "$digest"
            printf '%s\n' "$digest" > "$stage/.wheelset"
            if [[ -d $wheel_cache/$digest ]]; then
                printf 'hit\n'
            else
                printf 'miss\n'
            fi
        fi
        exit 0
        ;;
    cleanup)
        rm -rf -- "$stage"
        exit 0
        ;;
    install) ;;
    *) exit 2 ;;
esac

revision=${3:?Git commit SHA required}
is_revision "$revision"
[[ -d $stage && ! -L $stage ]]
read -r digest < "$stage/.wheelset"
is_digest "$digest"
release_dir="$root/releases/$revision"
wheels="$wheel_cache/$digest"
pending_restart=no
remove_failed=no
previous=$(readlink "$release_link" || true)
if [[ -n $previous ]]; then
    [[ $previous == "$root/releases/${previous##*/}" && -d $previous ]]
    is_revision "${previous##*/}"
fi
trap finish_install EXIT
trap '' PIPE
trap 'exit 143' HUP TERM
trap 'exit 130' INT

log "Verifying application archive for $revision."
read -r expected filename < "$stage/bot.tar.gz.sha256"
is_digest "$expected"
[[ $filename == bot.tar.gz ]]
(cd "$stage" && printf '%s  bot.tar.gz\n' "$expected" | sha256sum --strict --check)

[[ $(systemctl show "$service" --property=Type --value) == notify ]]
[[ $(systemctl show "$service" --property=ExecStart --value) == *"$release_link/.venv/bin/python"* ]]
if [[ $previous == "$release_dir" ]] && systemctl is-active --quiet "$service"; then
    log "Release $revision is already active."
    prune_releases_and_cache
    exit 0
fi
database_url_file=/etc/primateking-deploy/database-url
database_url=
if [[ ! -r $database_url_file ]]; then
    log "Cannot read the migration database URL from $database_url_file."
    exit 1
fi
IFS= read -r database_url < "$database_url_file" || true
if [[ -z $database_url ]]; then
    log "No migration database URL configured in $database_url_file."
    exit 1
fi

if [[ ! -d $wheels ]]; then
    log "Verifying and caching wheel set $digest."
    (cd "$stage" && printf '%s  wheels.tar.gz\n' "$digest" | sha256sum --strict --check)
    mkdir -- "$stage/wheels"
    tar -xzf "$stage/wheels.tar.gz" -C "$stage/wheels" --no-same-owner --no-same-permissions
    mv -T -- "$stage/wheels" "$wheels"
fi

if [[ ! -f $release_dir/.installed || $(<"$release_dir/.installed") != "$expected $digest" ]]; then
    log "Preparing offline virtual environment for $revision."
    if [[ $previous != "$release_dir" ]]; then
        remove_failed=yes
        rm -rf -- "$release_dir"
    fi
    # Virtual environments must be created at their final path.
    mkdir -p -- "$release_dir"
    tar -xzf "$stage/bot.tar.gz" -C "$release_dir" --no-same-owner --no-same-permissions
    timeout --kill-after=5s 45s python3.12 -m venv "$release_dir/.venv"
    timeout --kill-after=5s 90s "$release_dir/.venv/bin/python" -m pip install \
        --quiet --no-index --disable-pip-version-check --find-links "$wheels" -r "$release_dir/src/requirements.txt"
    "$release_dir/.venv/bin/python" -m pip check
    printf '%s\n' "$digest" > "$release_dir/.wheelset"
    printf '%s %s\n' "$expected" "$digest" > "$release_dir/.installed"
fi

# Reuse the verified files if a migration needs to be retried.
remove_failed=no
log "Applying database migrations for $revision."
if ! (
    cd -- "$release_dir/src" && export DATABASE_URL="$database_url" &&
        timeout --foreground --kill-after=5s 60s "$release_dir/.venv/bin/python" -B -m alembic upgrade head
); then
    log 'Migration failed before activating the release.'
    exit 1
fi
unset database_url

log "Activating $revision. Waiting for Discord command sync."
rm -f -- "$release_dir/.rollback"
pending_restart=yes
activate "$release_dir"
if ! sudo -n /usr/bin/systemctl restart "$service"; then
    systemctl status "$service" --no-pager -n 0 >&2 || true
    exit 1
fi
systemctl is-active --quiet "$service"
pending_restart=no
touch "$release_dir/.deployed"
log "Release $revision is active."

log 'Cleaning up retained releases and unused wheel sets.'
prune_releases_and_cache
