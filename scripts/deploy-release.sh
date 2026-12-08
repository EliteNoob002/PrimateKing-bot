#!/usr/bin/env bash
set -euo pipefail

: "${DEPLOY_HOST:?DEPLOY_HOST is required}" "${DEPLOY_USER:?DEPLOY_USER is required}"
: "${RUNNER_TEMP:?RUNNER_TEMP is required}"
[[ $DEPLOY_USER =~ ^[a-zA-Z0-9_.][a-zA-Z0-9_.-]*$ && $DEPLOY_HOST =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]]
stage="deploy-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
[[ $stage =~ ^deploy-[0-9]+-[0-9]+$ ]]
target="$DEPLOY_USER@$DEPLOY_HOST"
options=(-i "$RUNNER_TEMP/primateking-key" -o BatchMode=yes -o IdentitiesOnly=yes
    -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$RUNNER_TEMP/primateking-hosts"
    -o ConnectTimeout=8 -o ServerAliveInterval=10 -o ServerAliveCountMax=2)

remote() {
    local limit=$1 command=$2
    timeout --kill-after=5s "$limit" ssh "${options[@]}" "$target" "$command" < scripts/install-release.sh
}

fetch_artifact() {
    local kind=$1 limit artifact_id url
    case "$kind" in
        app) limit=95s ;;
        wheels) limit=445s ;;
        *) return 2 ;;
    esac
    [[ $BUILD_RUN_ID =~ ^[0-9]+$ && $RELEASE_SHA =~ ^[0-9a-f]{40}$ ]] || return 2
    artifact_id=$(gh api --method GET "repos/$GITHUB_REPOSITORY/actions/runs/$BUILD_RUN_ID/artifacts" \
        -f name="primateking-$kind-$RELEASE_SHA" --jq '[.artifacts[] | select(.expired | not)] | .[0].id // empty') || return
    if [[ ! $artifact_id =~ ^[0-9]+$ ]]; then
        echo "::error::The $kind artifact in build $BUILD_RUN_ID is missing or expired."
        return 1
    fi
    url=$(curl --silent --show-error --fail --connect-timeout 5 --max-time 10 --output /dev/null \
        --write-out '%{redirect_url}' -H "Authorization: Bearer $GH_TOKEN" \
        "https://api.github.com/repos/$GITHUB_REPOSITORY/actions/artifacts/$artifact_id/zip") || return
    [[ $url == https://* ]] || return 1
    echo "Downloading $kind artifact $artifact_id directly to VPS." >&2
    # Pass the expiring link over SSH stdin. The link never appears in commands or logs.
    { printf '%s\n' "$url"; cat scripts/install-release.sh; } |
        timeout --kill-after=5s "$limit" ssh "${options[@]}" "$target" \
        "IFS= read -r PK_ARTIFACT_URL && export PK_ARTIFACT_URL && exec bash -s -- fetch $stage $kind"
}

case "${1:?Deployment stage required}" in
    prepare)
        remote 40s "bash -s -- prepare $stage"
        ;;
    fetch)
        result=$(fetch_artifact "${2:?Artifact type required}")
        if [[ $2 == app ]]; then
            [[ $result == hit || $result == miss ]]
            echo "VPS wheel cache: $result."
            echo "cache=$result" >> "$GITHUB_OUTPUT"
        fi
        ;;
    install)
        [[ $RELEASE_SHA =~ ^[0-9a-f]{40}$ ]]
        # The VPS timeout leaves time for the installer's rollback trap to finish.
        remote 370s "timeout --kill-after=110s 240s bash -s -- install $stage $RELEASE_SHA"
        ;;
    cleanup)
        remote 40s "bash -s -- cleanup $stage"
        ;;
    *) exit 2 ;;
esac
