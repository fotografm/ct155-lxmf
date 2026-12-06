#!/bin/bash
# setup-host.sh — run ON x12-4 as root (deploy-host.sh on the desktop does this).
#
# 1. udev rule + helper: the RAK4631 RNode (by its USB serial) gets a stable
#    device node in /dev/ct155-rak/, bind-mounted into ct155 at /dev/rak.
# 2. ct168 gives the RAK up: its udev rule is disabled, its two passthrough
#    lines are removed (backups in /root), and ct168 is stopped.
# 3. Creates ct155-lxmf (unprivileged Debian 13) if it does not exist yet.
# 4. Adds the RAK passthrough lines to /etc/pve/lxc/155.conf and starts it.
#
#   bash setup-host.sh <ssh-pubkey-file>
#
# The nRF52840 has native USB and re-enumerates on every reset (ttyACM0 ->
# ttyACM1), so the rule matches the RNode app's USB ID + serial and the
# helper recreates the node with the current major:minor each time.
# Idempotent: an existing ct155 is left as it is apart from the two lxc lines.

set -euo pipefail

CTID=155
NAME=ct155-lxmf
# Site addresses are not kept in git: site.env (copied here by deploy-host.sh)
# sets IP=<ct-ip>/24, GW and DNS (see site.env.example).
for f in "$(dirname "${BASH_SOURCE[0]}")/site.env" "$(dirname "${BASH_SOURCE[0]}")/../site.env"; do [ -f "$f" ] && . "$f"; done
: "${IP:?set IP=<ct-ip>/24 in site.env}" "${GW:?set GW= in site.env}"
DNS=${DNS:-$GW}
TEMPLATE=local:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst
RAK_SERIAL=A1D903F3105B7AFC                 # udevadm info -q property -n /dev/ttyACM0 | grep SERIAL_SHORT
OLD_CT=168                                  # had the RAK until 2026-11-29
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PUBKEY=${1:-}
STAMP=$(date +%Y%m%d)

[ "$(id -u)" -eq 0 ] || { echo "Run as root"; exit 1; }

# ── 2 first: ct168 must let go before ct155 takes the RAK ────────────────────
echo "[1/4] ct$OLD_CT gives the RAK up"
OLDRULE=/etc/udev/rules.d/99-ct168-rak4631.rules
if [ -f "$OLDRULE" ]; then
    mv "$OLDRULE" /root/99-ct168-rak4631.rules.bak-$STAMP
    echo "     udev rule disabled (moved to /root/99-ct168-rak4631.rules.bak-$STAMP)"
fi
rm -f /dev/ct168-rak/rak4631
OLDCONF=/etc/pve/lxc/$OLD_CT.conf
if [ -f "$OLDCONF" ] && grep -q '^lxc\..*\(166:\|ct168-rak\)' "$OLDCONF"; then
    cp -p "$OLDCONF" /root/$OLD_CT.conf.bak-$STAMP-rak
    sed -i '/^lxc\.cgroup2\.devices\.allow: c 166:\* rwm$/d; /^lxc\.mount\.entry: \/dev\/ct168-rak /d' "$OLDCONF"
    echo "     passthrough lines removed (backup /root/$OLD_CT.conf.bak-$STAMP-rak)"
fi
if [ "$(pct status $OLD_CT 2>/dev/null)" = "status: running" ]; then
    pct shutdown $OLD_CT --timeout 60
    echo "     ct$OLD_CT stopped (no radio now)"
fi

# ── udev ─────────────────────────────────────────────────────────────────────
echo "[2/4] udev rule for the RAK4631 serial $RAK_SERIAL"
install -m 755 "$HERE/ct155-rak-node" /usr/local/sbin/ct155-rak-node
cat > /etc/udev/rules.d/99-ct155-rak4631.rules << EOF2
# RAK4631 RNode for ct155 (RNode app 239a:8029, not the 239a:0029 bootloader) — see /usr/local/sbin/ct155-rak-node
ACTION=="add", SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="239a", ENV{ID_MODEL_ID}=="8029", ENV{ID_SERIAL_SHORT}=="$RAK_SERIAL", RUN+="/usr/local/sbin/ct155-rak-node add %M %m"
ACTION=="remove", SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="239a", ENV{ID_MODEL_ID}=="8029", ENV{ID_SERIAL_SHORT}=="$RAK_SERIAL", RUN+="/usr/local/sbin/ct155-rak-node remove"
EOF2
# Under /dev, NOT /run: host /run is nodev and a bind mount inherits that.
echo 'd /dev/ct155-rak 0755 root root -' > /etc/tmpfiles.d/ct155-rak.conf
systemd-tmpfiles --create /etc/tmpfiles.d/ct155-rak.conf
udevadm control --reload
udevadm trigger --action=add --subsystem-match=tty --property-match=ID_SERIAL_SHORT=$RAK_SERIAL
sleep 1
if [ -e /dev/ct155-rak/rak4631 ]; then
    echo "     RAK present: $(ls -l /dev/ct155-rak/rak4631)"
else
    echo "     RAK not plugged in — the node appears when it is"
fi

# ── Container ────────────────────────────────────────────────────────────────
echo "[3/4] Container $CTID"
if pct status $CTID >/dev/null 2>&1; then
    echo "     exists — left unchanged"
else
    [ -f "$PUBKEY" ] || { echo "Need an SSH public key file for a new CT"; exit 1; }
    ping -c1 -W1 "${IP%/*}" >/dev/null 2>&1 && { echo "${IP%/*} answers ping — in use?"; exit 1; }
    pct create $CTID "$TEMPLATE" \
        --hostname $NAME --ostype debian --unprivileged 1 --features nesting=1 \
        --cores 1 --memory 1024 --swap 512 --rootfs local:8 \
        --net0 name=eth0,bridge=vmbr0,firewall=1,gw=$GW,ip=$IP,type=veth \
        --nameserver "$DNS" --onboot 1 --ssh-public-keys "$PUBKEY" \
        --description "Minimal LXMF LoRa node (copy of c38 ct175): rnsd owns the RAK4631 (from ct168). One page on :80: LXMF chat + noise graph, LoRa map, radio, services. Transport OFF. Repo/playbook ct155-lxmf."
fi

# ── RAK passthrough lines ────────────────────────────────────────────────────
echo "[4/4] Passthrough lines in /etc/pve/lxc/$CTID.conf"
CONF=/etc/pve/lxc/$CTID.conf
# 166 = ttyACM major. "optional": the CT still starts if the folder is missing.
for line in 'lxc.cgroup2.devices.allow: c 166:* rwm' \
            'lxc.mount.entry: /dev/ct155-rak dev/rak none bind,optional,create=dir 0 0'; do
    grep -qxF "$line" "$CONF" || echo "$line" >> "$CONF"
done
grep '^lxc\.' "$CONF" | sed 's/^/     /'

if [ "$(pct status $CTID)" != "status: running" ]; then
    pct start $CTID
    sleep 5
fi
pct status $CTID
pct exec $CTID -- ls -l /dev/rak/ 2>/dev/null || echo "     /dev/rak empty in the CT (RAK not plugged in)"
