#!/bin/bash
# deploy.sh — copy this repo into ct155 and run install.sh there (as root).
# Run on the desktop:  ./deploy.sh [ct-ip]
# Create the container first with ./deploy-host.sh.
set -euo pipefail

# Site addresses are not kept in git: give them on the command line or put
# them in site.env next to this script (copy site.env.example; site.env is ignored).
[ -f "$(dirname "$0")/site.env" ] && . "$(dirname "$0")/site.env"
CT=${1:-${CT:-}}
[ -n "${CT:-}" ] || { echo "Give the container IP: $0 <ip>, or set CT= in site.env (see site.env.example)"; exit 1; }
cd "$(dirname "$0")"

TAR=$(mktemp --suffix=.tar.gz)
trap 'rm -f "$TAR"' EXIT
tar --exclude=.git --exclude=__pycache__ -czf "$TAR" .

scp "$TAR" "root@$CT:/tmp/ct155-lxmf.tar.gz"
ssh "root@$CT" 'mkdir -p /home/user/ct155-lxmf && tar -xzf /tmp/ct155-lxmf.tar.gz -C /home/user/ct155-lxmf && rm /tmp/ct155-lxmf.tar.gz'
ssh "root@$CT" "bash /home/user/ct155-lxmf/install.sh"
