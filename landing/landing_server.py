"""
landing_server.py  —  ct155-lxmf (x12-4 LXC, RAK4631 RNode; copy of c38 ct155)

The ONE web page of ct155, on port 80. Runs as root (systemctl, reboot).

  GET  /                             index.html: chat + noise graph (left),
                                     LoRa map (top right), services (bottom right)
  GET  /static/...                   textsize.js, chart.umd.min.js
  /chat/...                          -> rns-web HTTP  127.0.0.1:8082
  /chatws                            -> rns-web WS    127.0.0.1:8083 (chat + noise)
  /map/ws                            -> rns-map WS    127.0.0.1:8085/ws
  /map/...                           -> rns-map HTTP  127.0.0.1:8085
  GET  /api/services                 status of the services
  POST /api/service/<name>/<action>  start | stop | restart
  GET  /api/rnode                    RNode interface up/down + noise (rnstatus -j)
  POST /api/reboot                   restart the container
  POST /api/shutdown                 stop the container (start it again on x12-4)
  GET  /api/radio                    RNode settings in the config + what runs now
  POST /api/radio                    new frequency / bandwidth / SF / CR, restart rnsd
  POST /api/radio/undo               the settings from before the last Apply
  POST /api/clear-announces          empty rns-web's announce list (chat partners
                                     too) + rns-map /reset (nodes, dots, Live Announces)

rns-web and rns-map listen on 127.0.0.1 only, so everything goes through :80.
When one of them is stopped its part of the page shows a "stopped" notice.
"""

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import aiohttp
from aiohttp import web

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [landing] %(levelname)s %(message)s',
    datefmt='%Y-%m-%dT%H:%M:%S',
)
log = logging.getLogger('landing')

PORT     = 80
APP_DIR  = Path('/home/user/ct155-lxmf')
VENV_BIN = Path('/home/user/venv/bin')
USER     = 'user'

CHAT_HTTP = 'http://127.0.0.1:8082'
CHAT_WS   = 'ws://127.0.0.1:8083'
MAP_HTTP  = 'http://127.0.0.1:8085'
MAP_WS    = 'ws://127.0.0.1:8085/ws'

# start = enable --now, stop = disable --now (stays off after a reboot),
# restart = restart. rns-web and rns-map are WantedBy=rnsd.service, so
# starting rnsd also starts whichever of them is enabled.
ALL_ACTIONS = ['start', 'stop', 'restart']
SERVICES = [
    {'name': 'rnsd',          'label': 'Reticulum rnsd (owns the RAK4631)', 'actions': ALL_ACTIONS},
    {'name': 'rns-web',       'label': 'LXMF chat (rns-web)',              'actions': ALL_ACTIONS},
    {'name': 'rns-map',       'label': 'LoRa map (rns-map)',               'actions': ALL_ACTIONS},
    {'name': 'ct155-landing', 'label': 'This page (port 80)',              'actions': []},
]
SVC_BY_NAME = {s['name']: s for s in SERVICES}

# ── Radio settings (the Radio pane) ──
# Only frequency, bandwidth, spreadingfactor and codingrate of this one
# interface are changed; txpower, airtime limits and comments stay as they are.
RNS_CONFIG  = Path('/home/user/.reticulum/config')
RADIO_BAK   = Path('/home/user/.reticulum/radio-backups')   # one file per Apply
RADIO_KEEP  = 10
RADIO_IFACE = 'RNode RAK4631'
RADIO_KEYS  = ('frequency', 'bandwidth', 'spreadingfactor', 'codingrate')
BAND_LO, BAND_HI = 869_400_000, 869_650_000   # 10 % duty sub-band, 500 mW ERP
BANDWIDTHS = [7800, 10400, 15600, 20800, 31250, 41700, 62500, 125000, 250000, 500000]
SFS = range(7, 13)
CRS = range(5, 9)
PRESETS = [
    {'name': 'NL / Munich', 'frequency': 869463000, 'bandwidth': 125000, 'spreadingfactor': 8,  'codingrate': 5},
    {'name': 'MUC 1',       'frequency': 869475000, 'bandwidth': 125000, 'spreadingfactor': 7,  'codingrate': 5},
    {'name': 'Old 869.525', 'frequency': 869525000, 'bandwidth': 250000, 'spreadingfactor': 10, 'codingrate': 5},
]
radio_lock = asyncio.Lock()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _run(cmd, timeout=5) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _svc_status(name: str) -> str:
    try:
        return _run(['systemctl', 'is-active', name], 3).stdout.strip() or 'unknown'
    except Exception:
        return 'unknown'


_cache = {}
def _cached(key, ttl, fn):
    """rnstatus takes about a second; several open tabs share one result."""
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (now, val)
    return val


_rnsd_ver = {}   # MainPID -> version, so the journal is read once per rnsd start
def _rnsd_version():
    """Version of the rnsd that runs now, from its own start-up line
    ("Started rnsd version 1.5.7"), looked up by its PID: not the installed
    package, which can differ after an upgrade without a restart."""
    try:
        pid = int(_run(['systemctl', 'show', '-p', 'MainPID', '--value', 'rnsd'], 3).stdout.strip() or 0)
    except Exception:
        return None
    if pid <= 0:
        return None
    if pid not in _rnsd_ver:
        try:
            out = _run(['journalctl', '_PID=%d' % pid, '-o', 'cat', '--no-pager'], 5).stdout
        except Exception:
            return None
        m = re.search(r'Started rnsd version (\S+)', out)
        if not m:
            return None   # not logged yet (just starting): try again next poll
        _rnsd_ver.clear()
        _rnsd_ver[pid] = m.group(1)
    return _rnsd_ver[pid]


def _get_rnode() -> dict:
    # Only ask when rnsd runs: an rnstatus started while rnsd is starting could
    # briefly become the shared instance (rnsd.service guards against that too).
    if _svc_status('rnsd') != 'active':
        return {'rnsd': False, 'up': None, 'noise': None}
    try:
        r = _run(['runuser', '-u', USER, '--', str(VENV_BIN / 'rnstatus'), '-j'], 10)
        data = json.loads(r.stdout)
    except Exception:
        return {'rnsd': True, 'up': None, 'noise': None}
    for i in data.get('interfaces', []):
        if 'RNode' in str(i.get('name', '')) or i.get('type') == 'RNodeInterface':
            return {'rnsd': True, 'up': bool(i.get('status')),
                    'noise': i.get('noise_floor'), 'bitrate': i.get('bitrate'),
                    'name': i.get('short_name') or i.get('name')}
    return {'rnsd': True, 'up': None, 'noise': None}


def _bitrate(r: dict) -> float:
    """On-air rate in bit/s, the same formula as RNS.Interfaces.RNodeInterface."""
    sf, cr, bw = r['spreadingfactor'], r['codingrate'], r['bandwidth']
    return sf * ((4.0 / cr) / (2 ** sf / (bw / 1000))) * 1000


def _radio_section(lines):
    """(start, end) line indexes of the [[RADIO_IFACE]] section body."""
    start = None
    for n, line in enumerate(lines):
        t = line.strip()
        if start is None:
            if t == '[[' + RADIO_IFACE + ']]':
                start = n + 1
        elif t.startswith('['):
            return start, n
    if start is None:
        raise ValueError('[[%s]] not found in %s' % (RADIO_IFACE, RNS_CONFIG))
    return start, len(lines)


def _read_radio(text=None) -> dict:
    lines = (text if text is not None else RNS_CONFIG.read_text()).splitlines()
    a, b = _radio_section(lines)
    out = {}
    for line in lines[a:b]:
        m = re.match(r'\s*(\w+)\s*=\s*(\S+)', line)
        if m and m.group(1) in RADIO_KEYS:
            out[m.group(1)] = int(float(m.group(2)))
    missing = [k for k in RADIO_KEYS if k not in out]
    if missing:
        raise ValueError('missing in [[%s]]: %s' % (RADIO_IFACE, ', '.join(missing)))
    return out


def _check_radio(r: dict) -> dict:
    """Return clean int values, or raise ValueError with a reason for the page."""
    try:
        v = {k: int(r[k]) for k in RADIO_KEYS}
    except (KeyError, TypeError, ValueError):
        raise ValueError('frequency, bandwidth, spreadingfactor and codingrate are all needed')
    if v['bandwidth'] not in BANDWIDTHS:
        raise ValueError('bandwidth must be one of the RNode values')
    if v['spreadingfactor'] not in SFS:
        raise ValueError('SF must be 7 to 12')
    if v['codingrate'] not in CRS:
        raise ValueError('CR must be 5 to 8 (4/5 to 4/8)')
    if v['bandwidth'] > BAND_HI - BAND_LO:
        raise ValueError('%g kHz is wider than the 250 kHz band' % (v['bandwidth'] / 1000))
    lo = v['frequency'] - v['bandwidth'] / 2
    hi = v['frequency'] + v['bandwidth'] / 2
    if lo < BAND_LO or hi > BAND_HI:
        raise ValueError('%.4f to %.4f MHz is outside 869.400 to 869.650 MHz; at %g kHz the '
                         'centre must be %.4f to %.4f MHz' % (
                             lo / 1e6, hi / 1e6, v['bandwidth'] / 1000,
                             (BAND_LO + v['bandwidth'] / 2) / 1e6, (BAND_HI - v['bandwidth'] / 2) / 1e6))
    return v


def _write_radio(v: dict, backup=True):
    """Back up the config (if asked), then change the four lines in place."""
    text = RNS_CONFIG.read_text()
    lines = text.splitlines(keepends=True)
    a, b = _radio_section([l.rstrip('\n') for l in lines])
    for n in range(a, b):
        m = re.match(r'(\s*)(\w+)(\s*=\s*)\S+(.*)', lines[n].rstrip('\n'))
        if m and m.group(2) in RADIO_KEYS:
            lines[n] = '%s%s%s%d%s\n' % (m.group(1), m.group(2), m.group(3), v[m.group(2)], m.group(4))
    new = ''.join(lines)
    _read_radio(new)  # must still parse
    st = RNS_CONFIG.stat()
    if backup:
        RADIO_BAK.mkdir(exist_ok=True)
        os.chown(RADIO_BAK, st.st_uid, st.st_gid)
        bak = RADIO_BAK / ('config.' + time.strftime('%Y%m%d-%H%M%S'))
        shutil.copy2(RNS_CONFIG, bak)
        os.chown(bak, st.st_uid, st.st_gid)
        for old in sorted(RADIO_BAK.glob('config.*'))[:-RADIO_KEEP]:
            old.unlink()
    tmp = RNS_CONFIG.with_name('.config.radio-tmp')
    tmp.write_text(new)
    os.chown(tmp, st.st_uid, st.st_gid)
    os.chmod(tmp, st.st_mode & 0o7777)
    os.replace(tmp, RNS_CONFIG)


def _backups():
    return sorted(RADIO_BAK.glob('config.*')) if RADIO_BAK.is_dir() else []


def json_resp(data, status=200):
    return web.json_response(data, status=status)


STOPPED_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<style>body{{margin:0;background:#0b0d12;color:#8888aa;font:13px monospace;
display:flex;align-items:center;justify-content:center;height:100vh;text-align:center}}
b{{color:#ee6666}}</style></head><body><div><b>{what} is stopped</b><br><br>
Start it under Services (bottom right).<br>This part reloads by itself once it runs.</div></body></html>"""


# ── Pass-through (HTTP + WebSocket) ───────────────────────────────────────────

async def _proxy_http(request: web.Request, base: str, tail: str, what: str):
    url = base + '/' + tail
    if request.query_string:
        url += '?' + request.query_string
    body = await request.read()
    try:
        async with request.app['client'].request(
                request.method, url, data=body or None,
                headers={k: v for k, v in request.headers.items()
                         if k.lower() in ('content-type', 'accept')},
                timeout=aiohttp.ClientTimeout(total=15)) as r:
            data = await r.read()
            hdrs = {k: v for k, v in r.headers.items()
                    if k.lower() in ('content-type', 'cache-control')}
            return web.Response(body=data, status=r.status, headers=hdrs)
    except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionError):
        return web.Response(text=STOPPED_PAGE.format(what=what), status=502,
                            content_type='text/html')


async def _proxy_ws(request: web.Request, target: str):
    client_ws = web.WebSocketResponse(heartbeat=30)
    await client_ws.prepare(request)
    try:
        async with request.app['client'].ws_connect(target, heartbeat=30) as backend:
            async def up():
                async for m in client_ws:
                    if m.type == aiohttp.WSMsgType.TEXT:
                        await backend.send_str(m.data)
                    elif m.type == aiohttp.WSMsgType.BINARY:
                        await backend.send_bytes(m.data)
                    else:
                        break
                await backend.close()

            async def down():
                async for m in backend:
                    if m.type == aiohttp.WSMsgType.TEXT:
                        await client_ws.send_str(m.data)
                    elif m.type == aiohttp.WSMsgType.BINARY:
                        await client_ws.send_bytes(m.data)
                    else:
                        break
                await client_ws.close()

            tasks = [asyncio.create_task(up()), asyncio.create_task(down())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
    except (aiohttp.ClientError, ConnectionError, asyncio.TimeoutError):
        pass  # backend stopped: close, the page reconnects by itself
    if not client_ws.closed:
        await client_ws.close()
    return client_ws


async def chat_http(request):
    return await _proxy_http(request, CHAT_HTTP, request.match_info['tail'], 'The LXMF chat (rns-web)')

async def chat_ws(request):
    return await _proxy_ws(request, CHAT_WS)

async def map_http(request):
    return await _proxy_http(request, MAP_HTTP, request.match_info['tail'], 'The LoRa map (rns-map)')

async def map_ws(request):
    return await _proxy_ws(request, MAP_WS)


# ── Page + API ────────────────────────────────────────────────────────────────

async def handle_index(request):
    return web.Response(text=(APP_DIR / 'landing' / 'index.html').read_text(),
                        content_type='text/html', headers={'Cache-Control': 'no-store'})


async def api_services(request):
    loop = asyncio.get_running_loop()
    out = []
    for s in SERVICES:
        row = {**s, 'status': await loop.run_in_executor(None, _svc_status, s['name'])}
        if s['name'] == 'rnsd':
            row['version'] = (await loop.run_in_executor(None, _rnsd_version)
                              if row['status'] == 'active' else None)
        out.append(row)
    return json_resp(out)


async def api_service_action(request):
    name, action = request.match_info['name'], request.match_info['action']
    svc = SVC_BY_NAME.get(name)
    if not svc or action not in svc['actions']:
        return json_resp({'ok': False, 'message': 'Not allowed'}, 403)
    cmd = {'start':   ['systemctl', 'enable', '--now', name],
           'stop':    ['systemctl', 'disable', '--now', name],
           'restart': ['systemctl', 'restart', name]}[action]
    loop = asyncio.get_running_loop()
    try:
        r = await loop.run_in_executor(None, lambda: _run(cmd, 90))
    except Exception as e:
        return json_resp({'ok': False, 'message': str(e)}, 500)
    ok = r.returncode == 0
    log.info('%s %s -> %s', action.upper(), name, 'ok' if ok else r.stderr.strip())
    return json_resp({'ok': ok, 'message': r.stderr.strip() or action + 'ed'})


async def api_rnode(request):
    loop = asyncio.get_running_loop()
    return json_resp(await loop.run_in_executor(None, _cached, 'rnode', 4, _get_rnode))


async def api_reboot(request):
    log.info('Container restart requested')
    asyncio.get_running_loop().call_later(1, lambda: subprocess.Popen(['systemctl', 'reboot']))
    return json_resp({'ok': True, 'message': 'Restarting the container…'})


async def api_shutdown(request):
    log.info('Container power off requested')
    asyncio.get_running_loop().call_later(1, lambda: subprocess.Popen(['systemctl', 'poweroff']))
    return json_resp({'ok': True, 'message': 'Powering off the container…'})


async def api_clear_announces(request):
    """The "Clear announce lists" button: rns-web's list + rns-map's nodes/feed."""
    out = {}
    for key, url in (('chat', CHAT_HTTP + '/clear-announces'), ('map', MAP_HTTP + '/reset')):
        try:
            async with request.app['client'].post(url, timeout=aiohttp.ClientTimeout(total=5)) as r:
                out[key] = await r.json(content_type=None) if r.status == 200 else None
        except (aiohttp.ClientError, asyncio.TimeoutError, ConnectionError, ValueError):
            out[key] = None
    ok1, ok2 = out['chat'] is not None, out['map'] is not None
    log.info('Clear announce lists: rns-web %s, rns-map %s', ok1, ok2)
    msg = '; '.join([
        'chat list: ' + ('%d cleared' % out['chat'].get('cleared', 0) if ok1 else 'rns-web not reachable'),
        'map: ' + ('reset' if ok2 else 'rns-map not reachable')])
    return json_resp({'ok': ok1 and ok2, 'message': msg})


async def api_radio_get(request):
    loop = asyncio.get_running_loop()
    try:
        cfg = _read_radio()
    except Exception as e:
        return json_resp({'ok': False, 'message': str(e)}, 500)
    live = await loop.run_in_executor(None, _cached, 'rnode', 2, _get_rnode)
    undo = None
    baks = _backups()
    if baks:
        try:
            undo = _read_radio(baks[-1].read_text())
        except Exception:
            undo = None
    return json_resp({
        'ok': True, 'config': cfg, 'config_bitrate': _bitrate(cfg),
        'live': live, 'busy': radio_lock.locked(), 'undo': undo,
        'presets': PRESETS, 'bandwidths': [b for b in BANDWIDTHS if b <= BAND_HI - BAND_LO], 'sfs': list(SFS), 'crs': list(CRS),
        'band': [BAND_LO, BAND_HI],
    })


async def _apply_radio(v: dict, backup: bool, what: str):
    loop = asyncio.get_running_loop()
    _cache.pop('rnode', None)
    await loop.run_in_executor(None, _write_radio, v, backup)
    log.info('RADIO %s: %.3f MHz / %g kHz / SF%d / CR%d -> restart rnsd', what,
             v['frequency'] / 1e6, v['bandwidth'] / 1000, v['spreadingfactor'], v['codingrate'])
    r = await loop.run_in_executor(None, lambda: _run(['systemctl', 'restart', 'rnsd'], 90))
    _cache.pop('rnode', None)
    if r.returncode != 0:
        return json_resp({'ok': False, 'message': 'config written, but rnsd restart failed: ' + r.stderr.strip()}, 500)
    return json_resp({'ok': True, 'message': 'rnsd restarted', 'config': v, 'config_bitrate': _bitrate(v)})


async def api_radio_set(request):
    if radio_lock.locked():
        return json_resp({'ok': False, 'message': 'a change is already running'}, 409)
    async with radio_lock:
        try:
            v = _check_radio(await request.json())
        except ValueError as e:
            return json_resp({'ok': False, 'message': str(e)}, 400)
        except Exception:
            return json_resp({'ok': False, 'message': 'bad request'}, 400)
        try:
            if v == _read_radio():
                return json_resp({'ok': False, 'message': 'these are the settings already in use'}, 400)
            return await _apply_radio(v, True, 'apply')
        except Exception as e:
            return json_resp({'ok': False, 'message': str(e)}, 500)


async def api_radio_undo(request):
    if radio_lock.locked():
        return json_resp({'ok': False, 'message': 'a change is already running'}, 409)
    async with radio_lock:
        baks = _backups()
        if not baks:
            return json_resp({'ok': False, 'message': 'nothing to undo'}, 400)
        try:
            v = _read_radio(baks[-1].read_text())
            resp = await _apply_radio(v, False, 'undo')
            if resp.status == 200:
                baks[-1].unlink()   # used up: the next Undo goes one further back
            return resp
        except Exception as e:
            return json_resp({'ok': False, 'message': str(e)}, 500)


async def on_startup(app):
    app['client'] = aiohttp.ClientSession()

async def on_cleanup(app):
    await app['client'].close()


def build_app():
    app = web.Application(client_max_size=1024 ** 2)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    r = app.router
    r.add_get('/',                                  handle_index)
    r.add_static('/static',                         APP_DIR / 'static')
    r.add_get('/chatws',                            chat_ws)
    r.add_route('*', '/chat/{tail:.*}',             chat_http)
    r.add_get('/map/ws',                            map_ws)
    r.add_route('*', '/map/{tail:.*}',              map_http)
    r.add_get('/api/services',                      api_services)
    r.add_post('/api/service/{name}/{action}',      api_service_action)
    r.add_get('/api/rnode',                         api_rnode)
    r.add_post('/api/reboot',                       api_reboot)
    r.add_post('/api/shutdown',                     api_shutdown)
    r.add_post('/api/clear-announces',              api_clear_announces)
    r.add_get('/api/radio',                         api_radio_get)
    r.add_post('/api/radio',                        api_radio_set)
    r.add_post('/api/radio/undo',                   api_radio_undo)
    return app


if __name__ == '__main__':
    log.info('ct155 landing page on port %d', PORT)
    web.run_app(build_app(), host='0.0.0.0', port=PORT, access_log=None)
