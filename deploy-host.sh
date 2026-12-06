#!/bin/bash
# deploy-host.sh — copy host/ to x12-4 and run setup-host.sh there (as root).
# Run on the desktop:  ./deploy-host.sh [x12-4-ip] [ssh-pubkey]
# Creates ct155 if missing, moves the RAK4631 from ct168 (ct168 is stopped), sets up the udev passthrough.
set -euo pipefail

# Site addresses are not kept in git: give them on the command line or put
# them in site.env next to this script (copy site.env.example; site.env is ignored).
[ -f "$(dirname "$0")/site.env" ] && . "$(dirname "$0")/site.env"
HOST=${1:-${HOST:-}}
[ -n "${HOST:-}" ] || { echo "Give the Proxmox host IP: $0 <ip>, or set HOST= in site.env (see site.env.example)"; exit 1; }
KEY=${2:-$HOME/.ssh/id_ed25519.pub}
cd "$(dirname "$0")"
[ -f "$KEY" ] || { echo "No such key: $KEY"; exit 1; }

ssh "root@$HOST" 'mkdir -p /root/ct155-host'
scp host/* $( [ -f site.env ] && echo site.env ) "$KEY" "root@$HOST:/root/ct155-host/"
ssh "root@$HOST" "bash /root/ct155-host/setup-host.sh /root/ct155-host/$(basename "$KEY")"
