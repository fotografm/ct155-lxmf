#!/bin/bash
# install.sh — ct155-lxmf: rnsd (owns the RAK4631), rns-web LXMF chat, rns-map,
# and the one page on :80 (ct155-landing). Run IN THE CONTAINER as root:
#   ./deploy.sh            (from the desktop: copies the repo, runs this)
#
#   rnsd           ~/.reticulum/config, RNode only, transport OFF
#   rns-web        127.0.0.1:8082 + :8083, LXMF name "ct155"
#                  identity ~/rns-web/lxmf-storage/identity (= its address)
#   rns-map        127.0.0.1:8085, ~/rns-map/nodes.db
#   ct155-landing  :80, passes /chat/ /chatws /map/ through to the two above
#
# Idempotent. ~/.reticulum/config is written only if missing; program files
# are always refreshed; identity, messages and nodes.db are kept.

set -euo pipefail

U=user
H=/home/$U
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV=$H/venv
PY_PINS=(rns==1.5.7 LXMF==1.2.1 aiohttp==3.11.11 msgpack==1.1.2 websockets==16.0 peewee==3.19.0)

[ "$(id -u)" -eq 0 ] || { echo "Run as root"; exit 1; }
[ "$APP_DIR" = "$H/ct155-lxmf" ] || { echo "Unpack the repo to $H/ct155-lxmf first"; exit 1; }

echo "[1/6] Packages"
export DEBIAN_FRONTEND=noninteractive
export LC_ALL=C.UTF-8     # the desktop forwards de_DE/en_GB locales the CT lacks
apt-get update -q
apt-get install -y -q python3-venv curl ca-certificates iproute2 nano >/dev/null

echo "[2/6] User $U (dialout, same SSH key as root)"
id $U >/dev/null 2>&1 || useradd -m -s /bin/bash $U 2>/dev/null
# deploy.sh unpacks the repo into ~user before the user exists: own the home
chown $U:$U $H
[ -e $H/.bashrc ] || install -o $U -g $U -m 644 /etc/skel/.bashrc /etc/skel/.profile $H/
usermod -aG dialout $U
install -d -o $U -g $U -m 700 $H/.ssh
if [ -f /root/.ssh/authorized_keys ] && [ ! -f $H/.ssh/authorized_keys ]; then
    install -o $U -g $U -m 600 /root/.ssh/authorized_keys $H/.ssh/authorized_keys
fi
chown -R $U:$U "$APP_DIR"

echo "[3/6] Python venv $VENV"
[ -x $VENV/bin/python ] || su - $U -c "python3 -m venv $VENV"
su - $U -c "$VENV/bin/pip install -q -U pip"
su - $U -c "$VENV/bin/pip install -q ${PY_PINS[*]}"
su - $U -c "$VENV/bin/pip freeze" > $H/requirements.lock.txt
chown $U:$U $H/requirements.lock.txt

echo "[4/6] Reticulum config"
install -d -o $U -g $U $H/.reticulum
if [ -e $H/.reticulum/config ]; then
    echo "     exists — left unchanged"
else
    install -o $U -g $U -m 644 "$APP_DIR/config/reticulum.config" $H/.reticulum/config
fi

echo "[5/6] rns-web + rns-map program files"
install -d -o $U -g $U $H/rns-web $H/rns-map $H/rns-map/static
install -o $U -g $U -m 755 "$APP_DIR/rns-web/rns-web.py" $H/rns-web/
install -o $U -g $U -m 644 "$APP_DIR/rns-web/rns-index.html" $H/rns-web/
install -o $U -g $U -m 644 "$APP_DIR/rns-map/rns_map.py" $H/rns-map/
# map page + the tooltip zoom fix (keeps the tooltip at the mouse when zoomed)
python3 - "$APP_DIR/rns-map/static/index.html" "$APP_DIR/static/rnsmap-zoomfix.js" $H/rns-map/static/index.html << 'EOT'
import sys
page = open(sys.argv[1]).read()
assert page.count("</body>") == 1
open(sys.argv[3], "w").write(page.replace("</body>", "<script>\n" + open(sys.argv[2]).read() + "</script>\n</body>"))
EOT
chown $U:$U $H/rns-map/static/index.html

echo "[6/6] systemd units"
UNITS=(rnsd rns-web rns-map ct155-landing)
for u in "${UNITS[@]}"; do install -m 644 "$APP_DIR/systemd/$u.service" /etc/systemd/system/; done
systemctl daemon-reload
systemctl enable "${UNITS[@]}"
systemctl restart rnsd
systemctl restart rns-web rns-map ct155-landing || true

sleep 12
echo
for u in "${UNITS[@]}"; do printf '     %-14s %s\n' "$u" "$(systemctl is-active "$u" || true)"; done
echo
journalctl -u rns-web -n 30 --no-pager | grep -E "our address|Display name" | tail -2 || true
echo "  Page   http://$(hostname -I | awk '{print $1}')/"
echo "  Back up $H/rns-web/lxmf-storage/identity"
