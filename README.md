# ct155-lxmf

A minimal Reticulum LXMF LoRa node with everything on **one web page on port
80**. A **RAK4631 WisBlock RNode** (868 MHz filter, the "white box") on USB of
**x12-4** (t6) is run by an unprivileged Debian 13 container, **ct155-lxmf,
198.51.100.155**. A copy of c38's ct175-lxmf (`~/Repos/ct175-lxmf`) with
its own identity; same page, same settings.

rnsd owns the radio. The LXMF chat (rns-web, the client from raspi20 /
fotografm/lxmf-webchat-app) and the LoRa map (rns-map) are shared-instance
clients of rnsd. RNode only (no AutoInterface, no TCP), **transport ON** (since
2026-12-01: ct155 relays announces and paths over LoRa).

```
 ┌──────────── ct155  LXMF LoRa node   [rnsd ●] [RNode ●] ───────── clock ┐
 │ LXMF chat (iframe /chat/)               │ LoRa map (iframe /map/)       │
 │   announces list (60 %), messages (40 %)│   dartboard, live announces   │
 │   [ Announce Now ]                      │                               │
 │                                         ├───────────────────────────────┤
 │                                         │ Radio: preset, freq, BW, SF,  │
 │                                         │ CR  [Apply] [Undo last]       │
 ├─────────────────────────────────────────┼───────────────────────────────┤
 │ RNode noise floor, 5 min (Chart.js)     │ Services start/stop/restart   │
 │                                         │ [Clear announce lists]        │
 │                                         │ [Restart CT] [Power off CT]   │
 └─────────────────────────────────────────┴───────────────────────────────┘
```
Narrower than 900 px the page becomes one column: chat, noise, map, radio,
services.

## How it fits together

```
 x12-4 host                               ct155-lxmf (LXC)
 RAK4631 ─USB (serial)─ udev ─ /dev/ct155-rak/rak4631 ══bind══ /dev/rak/rak4631
                                                                  │
                                                     rnsd (shared instance, transport ON) 
                                                       ├─ rns-web  127.0.0.1:8082 (page) + :8083 (WS)
                                                       └─ rns-map  127.0.0.1:8085 (page + WS)
                                                                  │
                         browser ── :80 ct155-landing ────────────┘
                                    /           index.html
                                    /chat/  ->  127.0.0.1:8082
                                    /chatws ->  127.0.0.1:8083   (chat + noise samples)
                                    /map/ws ->  127.0.0.1:8085/ws
                                    /map/   ->  127.0.0.1:8085
                                    /api/…      services, RNode status, radio, clear lists, restart / power off
```

Only port 80 is open to the LAN. rns-web and rns-map listen on 127.0.0.1.
When one of them is stopped, the proxy shows "… is stopped" in its pane; the
page reloads that pane by itself once the service runs again.

| Service | What | Notes |
|---|---|---|
| `rnsd` | owns the RAK4631 | `ExecStartPost` start-up race check (below) |
| `rns-web` | LXMF chat, name `ct155` | `Requires=`/`PartOf=rnsd`, waits for the shared instance |
| `rns-map` | LoRa dartboard | same; `RNS_MAP_HOST=127.0.0.1` |
| `ct155-landing` | the :80 page, runs as root | protected on the page (no stop button) |

**Services buttons:** Start = `enable --now`, Stop = `disable --now` (stays
off after a reboot), Restart = `restart`. Stopping rnsd stops rns-web and
rns-map (`PartOf`). They are `WantedBy=rnsd.service` as well, so Start rnsd
brings back whichever of them is enabled. **Restart CT / Power off CT** act
on the container (with a confirm). After Power off, start ct155 on x12-4.

**rnsd version** (green, before ACTIVE): the version the running rnsd wrote
in its own start-up line ("Started rnsd version …"), found in the journal by
its PID. Not the installed package, which can be newer after an upgrade
without a restart. Empty while rnsd is stopped.

**Clear announce lists** (with a confirm): `POST /api/clear-announces` on
the page calls rns-web `POST 127.0.0.1:8082/clear-announces` and rns-map
`POST 127.0.0.1:8085/reset`, then shows "Cleared: chat list: N cleared; map:
reset" next to the buttons.
- Chat: the whole Announces list is emptied, chat partners included. rns-web
  writes the time to `~/rns-web/announces-cleared-at`; from then on a chat
  partner is listed only if it has a message newer than that, so a reload
  stays empty. The messages stay in `messages.db`: a partner comes back in
  the list, with its full history, when it announces or sends a message
  again. Open chat panes get an `announces_cleared` event and empty at once.
- Map: the nodes table, all dots and the Live Announces feed (the same as
  the map's own Reset Nodes button).

**Ping** (📶 Ping in the chat's Messages header, enabled once a node is
selected; result in a popup). Reticulum has no ping that every node answers
(`rnprobe` only works where probes are on), but every LXMF / NomadNet /
propagation destination accepts a link. rns-web `ping_node`:
1. finds a path, requesting one if needed (up to 30 s), and recalls the
   identity;
2. matches the hash to `lxmf.delivery`, `lxmf.propagation` or
   `nomadnetwork.node`;
3. opens an `RNS.Link` with `track_phy_stats(True)` and waits (RNS's own
   timeout, ~13 s at 1 hop);
4. closes it again. About four small packets on air, no message.

The popup shows **Reply** (round trip ms, hops, interface, relay transport
hash for 2+ hops, **RSSI / SNR / Q** of the reply as ct155's RAK heard it,
link set-up rate, type, path known or found) or **No reply** and why. Signal
values are the last hop towards ct155 only. Interface, next hop and signal
come from rnsd over RPC (rns-web as a client only sees "Local shared
instance"). One ping at a time. WebSocket: `{"cmd":"ping","dest":…}` →
`ping_status`, `ping_result`; each result is logged
(`journalctl -u rns-web | grep "] Ping "`). An occasional "No reply" at
strong signal is a lost packet on the shared channel: Ping again.

**Reload after a restart:** rns-web sends its start time with the identity
message; the chat page reloads itself when it reconnects to a restarted
rns-web (not while text is typed in the message box), so it never keeps
running old page code after an update. The outer page also reloads the chat
pane when its 5 s service poll sees rns-web come back.

No login: anyone on the LAN can use the buttons.

**Behind an https reverse proxy** (e.g. a Cloudflare Tunnel + nginx with a
login) the page needs no changes: everything is on port 80, all URLs are
relative, and the websockets (`/chatws`, `/map/ws`) switch to `wss://` when the
page is opened over https. Proxy the whole host (`location /` to
`http://<ct-ip>:80`) with the `Upgrade`/`Connection` headers and long read
timeouts. Put the login on the proxy: anyone who gets in can change the radio,
stop services and restart or power off the container.

## Radio pane

Changes frequency, bandwidth, SF and CR of `[[RNode RAK4631]]` from the
page. txpower (22), airtime limits and comments are not touched.

- **Presets:** NL / Munich 869.463 / 125 / SF8 / CR5, MUC 1 869.475 / 125 /
  SF7 / CR5, Old 869.525 / 250 / SF10 / CR5. They fill the fields; editing a
  field makes it "Custom".
- **Checks** (page and server): the whole signal must fit in **869.400 to
  869.650 MHz** (at 125 kHz the centre is 869.4625 to 869.5875, at 250 kHz
  only 869.525); BW 7.8 to 250 kHz (RNode values); SF 7 to 12; CR 4/5 to 4/8.
  Bad values are never written.
- **Apply** (with a confirm): copies the config to
  `~/.reticulum/radio-backups/config.<date-time>` (last 10 kept), changes the
  four lines, restarts rnsd (chat and map restart with it). The page waits
  up to 30 s for the RNode to be Up with the matching on-air rate, then
  reloads the chat and map panes.
- **Undo last:** puts back the four values from the newest backup and
  restarts rnsd; that backup is then used up, so pressing it again goes one
  further back. If the RNode is not Up after 30 s the page says so in red
  and offers Undo; it never undoes by itself.
- The pane's top line shows the settings in the config, the on-air rate and
  "on air" (RNode Up, running rate matches the config), "RNode not up",
  "rnsd stopped", or "running settings differ" (config edited by hand,
  rnsd not restarted).
- `GET /api/radio`, `POST /api/radio` (JSON `frequency` Hz, `bandwidth` Hz,
  `spreadingfactor`, `codingrate`), `POST /api/radio/undo`.

## Changes against the copied code

- `rns-web/` — from ct168's copy of lxmf-webchat-app: `DISPLAY_NAME =
  "ct155"`; HTTP + WS bind 127.0.0.1; only the chat page and its WebSocket
  (no combined page, no built-in terminal); the page's WebSocket is
  `/chatws` on the same host and port; heading "LXMF Chat" (the outer page
  carries the green hostname); no own size control. Added 2026-11-30:
  `POST /clear-announces` + `~/rns-web/announces-cleared-at` (see Clear
  announce lists), and a message from someone not in the list adds them at
  once. Also 2026-11-30: Ping (`ping_node`, `run_ping`) and `SERVER_STARTED`
  (auto-reload). Announces : messages = 60 : 40 (`#announces-list` flex 3,
  `#messages-panel` flex 2 in `rns-index.html`).
  Added 2026-12-01:
  - **Only chat-capable announces are listed** (`lxmf.delivery`,
    `lxmf.propagation`, `nomadnetwork.node`). MeshChat also announces a
    `call.audio` destination under the same display name; when that hash won
    the name-based dedup, Ping said "unknown destination type" and chat went
    to the wrong address. An `lxmf.delivery` hash now always replaces another
    type with the same name (`_rehome_peer` moves the list entry and stored
    messages, WS event `announce_remove`).
  - **Ping safety net:** a non-LXMF/NomadNet hash is pinged via the same
    identity's `lxmf.delivery` address (`pinged_instead` in the result).
  - **Announce names:** LXMF sends a msgpack list `[name, stamp_cost, ...]`
    (LXMF >= 1.3: 4+ items plus trailing data); NomadNet nodes and old LXMF
    send plain UTF-8 text. msgpack is used only if the first byte is a
    fixarray (0x90-0x9f, never valid at the start of UTF-8), then only the
    first object is read. Without that check plain text was misread: Ding's
    node "Ding loramesh.org delivery stats" showed as **"68"** ("D" = 0x44 =
    msgpack integer 68).
  - Propagation-node names (2026-12-02): the announce is `[enabled,
    timebase, ..., {1: name}]`; the name is taken from the metadata map, and
    the decoder uses `strict_map_key=False` (msgpack refuses integer map keys
    by default, and the raw bytes were shown instead).
  - Names for senders/conversations stored without one (2026-12-02): taken
    from Reticulum's stored announce data (`known_name()`); decoding is one
    function, `name_from_app_data()`. Message times stay the sender's own.
  - Ping button: 15 px bold #66dd66 text, green border + glow.
- `rns-map/` — from ct168: `RNS_MAP_HOST` environment variable (default
  0.0.0.0); `static/index.html` uses `/map/ws`, `/map/reset`,
  `/map/api/config`, and the "Landing Page" button is removed.
  install.sh inlines `static/rnsmap-zoomfix.js` into the installed page.
  Ping animations remove their elements through `parentNode`: a reset
  rebuilds the animation layer, and the old code threw `removeChild`
  errors for pings still in flight.
- `landing/` — new: `landing_server.py` (aiohttp, page, proxy, API) and
  `index.html`. The noise graph is raspi20's (300 points, one per second,
  from rns-web's `noise_sample` events); Chart.js 4.4.0 is local in
  `static/chart.umd.min.js`.
- `static/textsize.js` — ct168's A− 100% A+ control, once on the outer
  page. CSS zoom on the outer page also scales the two frames.

## Radio

- RAK4631 WisBlock (nRF52840 + SX1262, max 22 dBm) behind an 868 MHz
  filter, RNode firmware 1.86, native USB `239a:8029`, serial
  `A1D903F3105B7AFC`. Moved from ct168 on 2026-11-29.
- NL parameters: **869.463 MHz / 125 kHz / SF8 / CR5**, txpower 22, airtime
  limits 10 % long / 33 % short. `mode = full`.
- `enable_transport = Yes` (since 2026-12-01, was No): ct155 repeats announces
  and path responses on LoRa, so nodes that can't hear each other directly
  (e.g. the Cardputer) see the nodes ct155 hears. Only interface is the RNode,
  so nothing from the internet is bridged onto the radio; airtime limits stay.
- **Announce rate limit OFF** (since 2026-12-02): `default_ar_target = 1`,
  `default_ar_grace = 1000` in `[reticulum]`; `rnstatus -A` shows
  `t:1s/p:0s/g:1000`. Reticulum's default (`DEFAULT_AR_TARGET = 3600`,
  `DEFAULT_AR_GRACE = 5`, RNS `Interface.py`) stops re-broadcasting a
  destination that announces more often than hourly once it has more than 5
  violations, until an hour has passed (`Transport.py`, `rate_blocked`). The
  path is still learned locally, so ct155's own chat list shows every announce,
  but nodes behind ct155 only got about one per hour: Ding's LXMF address
  announces every 15 min, and the Cardputer (2 hops) saw Ding's 07:33 announce
  but not 06:48/07:03/08:03 (confirmed on ct172/ct174, which record relayed
  copies as on-air hops 1). Turned off for experiments; for normal use
  `default_ar_target = 600` relays any node announcing at most every 10 min.
- Change frequency / BW / SF / CR in the **Radio pane** (above). Anything
  else: `~/.reticulum/config` with nano, then Restart rnsd on the page.

## RAK4631 passthrough (host side, `host/setup-host.sh`)

The nRF52840 has native USB and **re-enumerates on every reset** (ttyACM0 →
ttyACM1). Proxmox `dev0:` passes only the node that existed at CT start and
refuses to start the CT when the device is missing, so it is not used.

- `/etc/udev/rules.d/99-ct155-rak4631.rules` matches 239a:8029 (the RNode
  app, not the 239a:0029 bootloader) + USB serial `A1D903F3105B7AFC`, so any
  USB port works. It runs `/usr/local/sbin/ct155-rak-node`, which recreates
  `/dev/ct155-rak/rak4631` with the current major:minor, owner
  100000:100020 (= root:dialout in the CT), mode 660.
- `/etc/tmpfiles.d/ct155-rak.conf` recreates the folder at boot. It is in
  `/dev`, not `/run`: host `/run` is `nodev` and a bind mount inherits that.
- `/etc/pve/lxc/155.conf`:
  ```
  lxc.cgroup2.devices.allow: c 166:* rwm
  lxc.mount.entry: /dev/ct155-rak dev/rak none bind,optional,create=dir 0 0
  ```
  166 = ttyACM. The folder is bind-mounted, so the CT starts without the RAK
  and sees it after a replug or reset.
- A different RAK board: change `RAK_SERIAL` in `host/setup-host.sh`, rerun
  `./deploy-host.sh`.
- The RAK came from **ct168** (2026-11-29): setup-host.sh moves ct168's udev
  rule to `/root/99-ct168-rak4631.rules.bak-<date>`, removes its two lxc
  lines (backup `/root/168.conf.bak-<date>-rak`) and stops ct168. Only one
  container may own the RAK.

## Install / rebuild

From the desktop, in this repo:

```
./deploy-host.sh     # x12-4: ct168 lets go of the RAK, udev rule, create ct155, passthrough
./deploy.sh          # ct155: user, venv, config, rnsd/rns-web/rns-map/landing
```

On x12-4, once for a new CT (security-only unattended upgrades):
`pct push 155 /root/guest-upgrade.sh /root/guest-upgrade.sh --perms 755`
then `pct exec 155 -- bash /root/guest-upgrade.sh`.

Both scripts are idempotent. install.sh never overwrites
`~/.reticulum/config`; it keeps the identity, `messages.db` and `nodes.db`.
To keep the old address on a rebuild, copy the identity back (below) before
rns-web first starts, or stop rns-web, copy it, start it.

## Address and identity

| What | Value |
|---|---|
| LXMF chat (rns-web), name `ct155` | `b569266b1b663f6ba55be2bb81cf4b38` |
| Identity file | `~/rns-web/lxmf-storage/identity` (chmod 600) |
| Backup | desktop `~/Notes/backups/ct155/rns-web-identity-b569266b` (scp -p) |

## Files in the container

| Path | What |
|---|---|
| `~/ct155-lxmf/` | this repo (landing server + page, static, units, scripts) |
| `~/venv/` | rns 1.5.7, LXMF 1.2.1, aiohttp 3.11.11, websockets 16.0 (rnsd and all three servers) |
| `~/.reticulum/config` | rnsd config |
| `~/rns-web/` | rns-web.py, rns-index.html, `messages.db`, `lxmf-storage/`, `announces-cleared-at` (time of the last Clear) |
| `~/rns-map/` | rns_map.py, `static/index.html`, `nodes.db` |

## rnsd start-up race (fixed in rnsd.service)

Anything that runs `rnstatus` while rnsd is starting can briefly become the
shared instance itself; rnsd then runs as a client that never opens the
radio. `ExecStartPost` waits until `ss -xlpn` shows `@rns/default` owned by
rnsd's `$MAINPID` and fails the start (→ restart) otherwise. The page asks
`rnstatus` only while rnsd is active.

## Troubleshooting

- `journalctl -u rnsd -u rns-web -u rns-map -u ct155-landing -f`
- `runuser -u user -- ~user/venv/bin/rnstatus` — RNode RAK4631 must be Up.
- RNode badge "down": is `/dev/rak/rak4631` there in the CT
  (`ls -l /dev/rak/`)? On x12-4: `lsusb | grep 239a` — 239a:8029 is the
  RNode app; 239a:0029 means the RAK sits in its bootloader.
- A node shows up with a number as its name (e.g. "68"): an rns-web older
  than 2026-12-01 misread a plain-text announce name as msgpack. Update
  rns-web.py.
- Ping says "unknown destination type": the list held a MeshChat
  `call.audio` hash. Fixed 2026-12-01 (see Changes); with older code, Clear
  announce lists and wait for the node's next announce.

## Site addresses

No real IP addresses are kept in this repository: the examples use the
documentation ranges 192.0.2.x / 198.51.100.x / 203.0.113.x. Give your own
addresses on the command line, or copy `site.env.example` to `site.env` next
to the scripts and fill it in once. `site.env` is listed in `.gitignore`, so it
never ends up in git.

## License

MIT
