#!/bin/bash
# One-time setup of the public download + update page github.com/iwuvu/merope-releases (merope/updater.py reads
# latest.json there, so installed copies update with no GitHub key). Run once, from Git Bash:
#     bash merope/scripts/setup_public_releases.sh
# It creates the public repo (empty apart from what each release publishes: installers + the merope/ update bundle),
# a deploy key that can write ONLY to that repo, and stores the key's private half as the Actions secret
# RELEASES_DEPLOY_KEY in iwuvu/Merope. The private key never stays on disk.
set -euo pipefail
PUB=iwuvu/merope-releases
gh repo view "$PUB" >/dev/null 2>&1 || gh repo create "$PUB" --public --description "Merope downloads and updates"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
ssh-keygen -q -t ed25519 -N "" -C merope-release-bot -f "$TMP/key"
gh repo deploy-key add "$TMP/key.pub" -R "$PUB" --allow-write -t "Merope release workflow $(date +%F)"
gh secret set RELEASES_DEPLOY_KEY -R iwuvu/Merope < "$TMP/key"
echo "done: $PUB is public, and the release workflow can publish to it"
