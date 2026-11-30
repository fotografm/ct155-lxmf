#!/bin/bash
# deploy.sh — copy this repo into ct155 and run install.sh there (as root).
# Run on the desktop:  ./deploy.sh [ct-ip]
# Create the container first with ./deploy-host.sh.
set -euo pipefail

CT=${1:-192.168.177.155}
cd "$(dirname "$0")"

TAR=$(mktemp --suffix=.tar.gz)
trap 'rm -f "$TAR"' EXIT
tar --exclude=.git --exclude=__pycache__ -czf "$TAR" .

scp "$TAR" "root@$CT:/tmp/ct155-lxmf.tar.gz"
ssh "root@$CT" 'mkdir -p /home/user/ct155-lxmf && tar -xzf /tmp/ct155-lxmf.tar.gz -C /home/user/ct155-lxmf && rm /tmp/ct155-lxmf.tar.gz'
ssh "root@$CT" "bash /home/user/ct155-lxmf/install.sh"
