# Smart relay for ESP32-C3 (MicroPython)
# First start : creates the hotspot Relay-XXXXXX with a page to choose home Wi-Fi.
# Afterwards  : joins the saved home Wi-Fi by itself and serves the ON/OFF page there.
# Wi-Fi gone  : the hotspot comes back, and the saved Wi-Fi is retried.
# Hold BOOT for 5 seconds to forget the saved Wi-Fi.
# Updates     : installs new versions published with tools/publish.py by itself.
# On the board this file is app.py, started by launcher.py (main.py).
import asyncio
import binascii
import gc
import hashlib
import json
import machine
import network
import ntptime
import os
import socket
import ssl
import time
from machine import Pin

from secrets import HOTSPOT_PASSWORD

VERSION = 1            # raised by tools/publish.py

LED_PIN = 6            # onboard red LED, HIGH = on
RELAY_PIN = 4          # to the relay board's GPIO0 hole, LOW = relay on
BUTTON_PIN = 9         # BOOT button, LOW = pressed
STATE_FILE = "state.txt"
WIFI_FILE = "wifi.json"
HOTSPOT_IP = "192.168.4.1"
CONNECT_SECONDS = 20   # how long to wait for the home Wi-Fi
RETRY_SECONDS = 60     # how often to retry when the home Wi-Fi is missing
HOTSPOT_LINGER = 180   # hotspot stays on this long after setup succeeds

UPDATE_HOST = "raw.githubusercontent.com"
UPDATE_PATH = "/kinngnaresh/esp32-relay-updates/main/"
UPDATE_HOURS = 6       # how often to look for a new version
MAX_UPDATE_SIZE = 200000

DEVICE_ID = machine.unique_id()[-3:].hex()
HOTSPOT_NAME = "Relay-" + DEVICE_ID.upper()
HOSTNAME = "relay-" + DEVICE_ID

# Shortcut icon: white power symbol on green (PNG)
ICON = binascii.a2b_base64(
    "iVBORw0KGgoAAAANSUhEUgAAALQAAAC0AQMAAAAHA5RxAAAABlBMVEUVgD3///9FZZwbAAABn0lEQVR42u3WQZKE"
    "IAwF0KZcuPQIXGFuwNH0aBzFI/SyFxaMIZFOPnSNi3ExNbLo0tcqECXh8bjb3e62tynf/nv+VTw2/iz+RHbsL/SR"
    "PaF79ryAB3HseBZfodssDh0Ph28wnMMTxkAcYuGr24GG6nagc3U7ULqOnO6zvhT31h2Nj3y0ExtoPuSDnVi5jNzZ"
    "idF0+f1an2h4xedsPYqHbMOwiHsTiKA8Gj++q8n4nA4fTYA+eZll8cEEqESluDvjfMLfuQ7oZ1+rzy8dfuXbGY/V"
    "w6Zfi/J0xpfq/gKftGfMDPr3Cv/Lx4taIhhn8XSFvxdVOOGD9ua7lSV4wp32Zh2pJfiDq5PO+u35phM75A2Z+nrC"
    "31ltgny11NcYMe/Bkb075CavSiFo8jDPJDV5uyZ8yPPmAC6DulDrk2/qS6z1CusU/79CXXtxP1DXPHc8Yh2cGDzW"
    "zf3CZ3l8wrpMsv+7YR2nG/Yf3EDMmduK+wRx3Cd4cdxXjMzNPsSxN/uWB3uzz5GOY2cXRa3dR7n+4/lBseNjZ5Sd"
    "T/Bud/sH7RtOzr0bx1DsXQAAAABJRU5ErkJggg==")

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Relay control</title>
<meta name="apple-mobile-web-app-title" content="Relay">
<link rel="icon" type="image/png" sizes="180x180" href="/icon.png">
<link rel="apple-touch-icon" href="/icon.png">
<style>
body{font-family:system-ui,sans-serif;margin:0 auto;max-width:360px;padding:32px 20px;
background:#f3f4f6;color:#111827;text-align:center}
h1{font-size:22px;margin:0}h2{font-size:18px;margin:0 0 12px}
#s{font-size:44px;font-weight:700;margin:16px 0}
button{width:100%;padding:18px;font-size:20px;font-weight:600;border:0;
border-radius:12px;color:#fff;margin-bottom:14px}
button:disabled{opacity:.5}
#on{background:#15803d}#off{background:#b91c1c}
#save{background:#1d4ed8}#scan{background:#4b5563}
#setup,#link{background:#fff;border-radius:14px;padding:18px;margin-top:18px;text-align:left}
label{display:block;font-weight:600;margin-bottom:12px}
select,input{width:100%;box-sizing:border-box;font-size:17px;padding:12px;margin-top:6px;
border:1px solid #6b7280;border-radius:8px;background:#fff;color:#111827}
#msg,#link a{overflow-wrap:anywhere}
#link a{display:block;font-size:18px;color:#1d4ed8;margin-bottom:8px}
#link button{background:#1d4ed8;padding:14px;font-size:17px}
#link ol,#link ul{padding-left:20px;margin:8px 0}#link li{margin-bottom:8px}
[hidden]{display:none}
</style></head><body>
<h1>Relay control</h1>
<p id="s" role="status">...</p>
<button id="on">ON</button>
<button id="off">OFF</button>
<form id="setup" hidden>
<h2>Connect to your home Wi-Fi</h2>
<label>Wi-Fi network<select id="ssid"><option value="">Searching...</option></select></label>
<label>Wi-Fi password<input id="pw" type="password" maxlength="63" autocomplete="off"></label>
<button id="save">Save and connect</button>
<button id="scan" type="button">Search again</button>
<p id="msg" role="status"></p>
</form>
<section id="link" hidden>
<h2>Open this page next time</h2>
<ol id="steps" hidden>
<li>Tap <b>Copy address</b>.</li>
<li>Join <b id="net"></b> on your phone.</li>
<li>Paste the address in your browser.</li>
</ol>
<a id="u1"></a><button id="c1" type="button">Copy address</button>
<p>This name also works on many phones, even if the numbers above change:</p>
<a id="u2"></a><button id="c2" type="button">Copy name</button>
<div id="home" hidden>
<h2>Add a shortcut to your phone</h2>
<ul>
<li><b>Android (Chrome):</b> tap the menu (three dots), then <b>Add to Home screen</b>.</li>
<li><b>iPhone (Safari):</b> tap <b>Share</b>, then <b>Add to Home Screen</b>.</li>
</ul>
</div>
</section>
<p id="v"></p>
<script>
const $=id=>document.getElementById(id);
let first=true,busy=false;
async function api(path,data){
 const o={cache:'no-store'};
 if(data!==undefined){o.method='POST';o.headers={'X-Relay':'1'};o.body=JSON.stringify(data);}
 const r=await fetch(path,o);const j=await r.json();
 if(!r.ok)throw new Error(j.error||'Request failed');return j;
}
function show(j){
 $('s').textContent=j.on?'ON':'OFF';$('v').textContent='Version '+j.version;$('setup').hidden=!j.setup;
 const w=j.wifi;busy=w.phase==='connecting';$('save').disabled=$('scan').disabled=busy;
 if(busy)$('msg').textContent='Connecting to '+w.ssid+'... Your phone may leave the hotspot for a moment.';
 else if(w.phase==='failed')$('msg').textContent=w.error;
 else if(w.phase==='connected')$('msg').textContent='Connected and saved. See the steps below.';
 const linked=w.phase==='connected';$('link').hidden=!linked;
 if(linked){link('u1','http://'+w.ip);link('u2','http://'+w.host+'.local');
  $('net').textContent=w.ssid;$('steps').hidden=!j.setup;$('home').hidden=j.setup;}
 if(j.setup&&first){first=false;scan();}
}
function link(id,url){if($(id).textContent!==url){$(id).textContent=url;$(id).href=url;}}
async function copy(id,btn){
 const text=$(id).textContent,label=btn.dataset.label||(btn.dataset.label=btn.textContent);let ok=false;
 try{await navigator.clipboard.writeText(text);ok=true;}
 catch(e){const t=document.createElement('textarea');t.value=text;t.readOnly=true;
  t.style.position='fixed';t.style.opacity='0';document.body.append(t);t.select();
  t.setSelectionRange(0,text.length);ok=document.execCommand('copy');t.remove();}
 btn.textContent=ok?'Copied':'Press and hold the address to copy it';
 setTimeout(()=>{btn.textContent=label;},2500);
}
$('c1').onclick=e=>copy('u1',e.target);$('c2').onclick=e=>copy('u2',e.target);
async function refresh(){
 try{show(await api('/state'));}
 catch(e){$('s').textContent='Not connected';
 if(busy)$('msg').textContent='Hotspot lost for a moment. Rejoin it if your phone does not return.';}
}
async function scan(){
 $('scan').disabled=true;
 try{const list=(await api('/scan',{})).networks,box=$('ssid');box.textContent='';
 for(const n of list){const o=document.createElement('option');o.value=o.textContent=n;box.append(o);}
 if(!list.length){const o=document.createElement('option');o.value='';o.textContent='No networks found';box.append(o);}
 }catch(e){$('msg').textContent='Search failed. Try again.';}
 $('scan').disabled=busy;
}
async function press(p){try{show(await api(p,{}));}catch(e){$('s').textContent='Not connected';}}
$('on').onclick=()=>press('/on');$('off').onclick=()=>press('/off');$('scan').onclick=scan;
$('setup').onsubmit=async e=>{e.preventDefault();
 try{show(await api('/wifi',{ssid:$('ssid').value,password:$('pw').value}));}
 catch(e){$('msg').textContent=e.message;}};
refresh();setInterval(refresh,2500);
</script></body></html>"""


# ---------- relay and saved files ----------

def load_state():
    try:
        with open(STATE_FILE) as f:
            return f.read().strip() == "1"
    except OSError:
        return False                       # first start: off


is_on = load_state()                       # restored before Wi-Fi starts
relay = Pin(RELAY_PIN, Pin.OPEN_DRAIN, Pin.PULL_UP, value=0 if is_on else 1)
led = Pin(LED_PIN, Pin.OUT, value=1 if is_on else 0)
button = Pin(BUTTON_PIN, Pin.IN, Pin.PULL_UP)


def set_state(on):
    global is_on
    relay.value(0 if on else 1)
    led.value(1 if on else 0)
    if on != is_on:                        # only write to flash on a change
        is_on = on
        with open(STATE_FILE, "w") as f:
            f.write("1" if on else "0")
    print("ON" if on else "OFF")


def load_wifi():
    try:
        with open(WIFI_FILE) as f:
            d = json.load(f)
        return d["ssid"], d["password"]
    except (OSError, ValueError, KeyError):
        return None


def save_wifi(ssid, password):
    with open(WIFI_FILE + ".tmp", "w") as f:
        json.dump({"ssid": ssid, "password": password}, f)
    os.rename(WIFI_FILE + ".tmp", WIFI_FILE)   # survives a power cut midway


# ---------- Wi-Fi ----------

network.hostname(HOSTNAME)
sta = network.WLAN(network.STA_IF)
ap = network.WLAN(network.AP_IF)
wifi = {"phase": "idle", "ssid": "", "ip": "", "host": HOSTNAME, "error": ""}
connecting = False
hotspot_off_at = None                      # time to switch the hotspot off


def start_hotspot():
    global hotspot_off_at
    hotspot_off_at = None
    if not ap.active():
        ap.active(True)
        ap.config(ssid=HOTSPOT_NAME, key=HOTSPOT_PASSWORD, security=network.WLAN.SEC_WPA2)
        print("Hotspot:", HOTSPOT_NAME, " Page: http://" + HOTSPOT_IP)


def reason(status):
    if status in (2, 15, 202, 204):
        return "Could not connect. Check the Wi-Fi password."
    if status in (201, 210, 211, 212):
        return "Network not found. The ESP32 only works with 2.4 GHz Wi-Fi."
    return "Could not connect. Move closer to the router and try again."


async def connect(ssid, password):
    """Try to join a Wi-Fi network. Returns True when connected."""
    global connecting
    connecting = True
    wifi.update(phase="connecting", ssid=ssid, ip="", error="")
    status = 0
    try:
        sta.active(True)
        try:
            sta.disconnect()
        except OSError:
            pass
        await asyncio.sleep_ms(300)
        sta.config(reconnects=2)
        if password:
            sta.connect(ssid, password)
        else:
            sta.connect(ssid)
        for i in range(CONNECT_SECONDS * 4):
            await asyncio.sleep_ms(250)
            if sta.isconnected():
                ip = sta.ifconfig()[0]
                wifi.update(phase="connected", ip=ip)
                print("Connected to home Wi-Fi. Page: http://{} or http://{}.local".format(ip, HOSTNAME))
                return True
            status = sta.status()
            if i > 8 and status != network.STAT_CONNECTING:
                break                      # gave up before the time limit
        sta.disconnect()
    except (OSError, ValueError, RuntimeError) as e:
        print("Wi-Fi error:", e)
    finally:
        connecting = False
    wifi.update(phase="failed", error=reason(status))
    print("Home Wi-Fi failed, status", status)
    return False


async def set_up_wifi(ssid, password):
    """Called from the setup page: only working details are saved."""
    global hotspot_off_at
    if await connect(ssid, password):
        save_wifi(ssid, password)
        hotspot_off_at = time.ticks_add(time.ticks_ms(), HOTSPOT_LINGER * 1000)


async def keep_wifi():
    """Join the saved Wi-Fi at start, and look after the connection."""
    global hotspot_off_at
    saved = load_wifi()
    if not (saved and await connect(*saved)):
        start_hotspot()
    last_try = time.ticks_ms()
    while True:
        await asyncio.sleep(1)
        now = time.ticks_ms()
        if connecting:
            last_try = now
        elif sta.isconnected():
            last_try = now
            if ap.active():
                if hotspot_off_at is None:
                    hotspot_off_at = time.ticks_add(now, HOTSPOT_LINGER * 1000)
                elif time.ticks_diff(now, hotspot_off_at) >= 0:
                    ap.active(False)
                    hotspot_off_at = None
                    print("Hotspot off")
        elif load_wifi():
            if not ap.active():            # connection was just lost
                if not await connect(*load_wifi()):
                    start_hotspot()
            elif (time.ticks_diff(now, last_try) > RETRY_SECONDS * 1000
                    and not ap.status("stations")):
                await connect(*load_wifi())    # nobody is using the hotspot


async def watch_button():
    held = 0
    while True:
        await asyncio.sleep_ms(100)
        held = held + 1 if button.value() == 0 else 0
        if held >= 50:
            print("Forgetting the saved Wi-Fi")
            try:
                os.remove(WIFI_FILE)
            except OSError:
                pass
            while button.value() == 0:     # blink until BOOT is released
                led.value(1 - led.value())
                await asyncio.sleep_ms(100)
            await asyncio.sleep_ms(200)
            machine.reset()


# ---------- web page ----------

def from_hotspot(peer):
    return ap.active() and peer.startswith("192.168.4.")


def info(peer):
    return {"on": is_on, "version": VERSION, "setup": from_hotspot(peer), "wifi": wifi}


def scan():
    sta.active(True)
    names = []
    for found in sorted(sta.scan(), key=lambda n: -n[3]):   # strongest first
        try:
            name = found[0].decode()
        except UnicodeError:
            continue
        if name and name != HOTSPOT_NAME and name not in names:
            names.append(name)
    return names


def check_wifi(data):
    """Returns an error message, or None when the details look usable."""
    ssid, password = data.get("ssid"), data.get("password")
    if not isinstance(ssid, str) or not isinstance(password, str):
        return "Choose a network and enter its password."
    if not 1 <= len(ssid.encode()) <= 32:
        return "Choose a Wi-Fi network first."
    if password and not 8 <= len(password.encode()) <= 63:
        return "The Wi-Fi password must have 8 to 63 characters."
    return None


def respond(method, path, trusted, body, peer):
    if method == "GET" and path == "/":
        return "200 OK", PAGE
    if method == "GET" and path == "/icon.png":
        return "200 OK", ICON
    if method == "GET" and path == "/state":
        return "200 OK", info(peer)
    if method == "POST" and not trusted:   # blocks other websites' requests
        return "403 Forbidden", {"error": "Not allowed"}
    if method == "POST" and path in ("/on", "/off"):
        set_state(path == "/on")
        return "200 OK", info(peer)
    if method == "POST" and path in ("/scan", "/wifi"):
        if not from_hotspot(peer):
            return "403 Forbidden", {"error": "Wi-Fi can only be changed from the hotspot"}
        if connecting:
            return "409 Conflict", {"error": "Already connecting. Please wait."}
        if path == "/scan":
            return "200 OK", {"networks": scan()}
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        error = check_wifi(data if isinstance(data, dict) else {})
        if error:
            return "400 Bad Request", {"error": error}
        wifi.update(phase="connecting", ssid=data["ssid"], ip="", error="")
        asyncio.create_task(set_up_wifi(data["ssid"], data["password"]))
        return "200 OK", info(peer)
    if method == "GET" and from_hotspot(peer):
        return "302 Found", None           # makes phones open the setup page
    return "404 Not Found", {"error": "Not found"}


async def read_request(reader):
    parts = (await reader.readline()).decode().split()
    length, trusted = 0, False
    while True:
        line = (await reader.readline()).strip()
        if not line:
            break
        key, _, value = line.decode().partition(":")
        key = key.lower()
        if key == "content-length":
            length = int(value)
        elif key == "x-relay":
            trusted = True
    if not 0 <= length <= 1024:
        raise ValueError
    body = await reader.readexactly(length) if length else b""
    return parts[0], parts[1].split("?")[0], trusted, body


async def handle(reader, writer):
    try:
        method, path, trusted, body = await asyncio.wait_for(read_request(reader), 5)
        peer = writer.get_extra_info("peername")[0]
        status, out = respond(method, path, trusted, body, peer)
        extra, kind = "", "application/json"
        if out is None:
            extra, out = "Location: http://" + HOTSPOT_IP + "/\r\n", ""
        elif isinstance(out, bytes):
            kind = "image/png"
        elif isinstance(out, str):
            kind = "text/html; charset=utf-8"
        else:
            out = json.dumps(out)
        if not isinstance(out, bytes):
            out = out.encode()
        writer.write("HTTP/1.1 {}\r\nContent-Type: {}\r\nContent-Length: {}\r\n{}"
                     "Cache-Control: no-store\r\nConnection: close\r\n\r\n"
                     .format(status, kind, len(out), extra).encode())
        writer.write(out)
        await writer.drain()
    except (OSError, IndexError, ValueError, EOFError, asyncio.TimeoutError):
        pass                               # phone went away or sent rubbish
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except OSError:
            pass


# ---------- makes the setup page pop up on phones ----------

def dns_reply(query):
    """Answer every name lookup with the hotspot's own address."""
    end = query.index(b"\x00", 12) + 5
    question = query[12:end]
    is_a = question[-4:-2] == b"\x00\x01"
    reply = query[:2] + b"\x81\x80\x00\x01" + (b"\x00\x01" if is_a else b"\x00\x00") + b"\x00\x00\x00\x00" + question
    if is_a:
        address = bytes(int(n) for n in HOTSPOT_IP.split("."))
        reply += b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x00\x00\x04" + address
    return reply


async def answer_dns():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setblocking(False)
    s.bind(("0.0.0.0", 53))
    while True:
        try:
            query, peer = s.recvfrom(512)
            if from_hotspot(peer[0]):
                s.sendto(dns_reply(query), peer)
        except (OSError, ValueError, IndexError):
            await asyncio.sleep_ms(50)


# ---------- updates from GitHub ----------

def read_json(name):
    try:
        with open(name) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def remove(name):
    try:
        os.remove(name)
    except OSError:
        pass


async def download(name, sink):
    """Fetch one file from GitHub, checking GitHub's certificate."""
    gc.collect()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.verify_mode = ssl.CERT_REQUIRED
    with open("roots.pem", "rb") as f:
        ctx.load_verify_locations(cadata=f.read())
    reader, writer = await asyncio.wait_for(asyncio.open_connection(
        UPDATE_HOST, 443, ssl=ctx, server_hostname=UPDATE_HOST), 30)
    try:
        writer.write("GET {}{} HTTP/1.0\r\nHost: {}\r\nUser-Agent: esp32-relay\r\n\r\n"
                     .format(UPDATE_PATH, name, UPDATE_HOST).encode())
        await writer.drain()
        status = (await asyncio.wait_for(reader.readline(), 20)).split()
        if len(status) < 2 or status[1] != b"200":
            raise ValueError("GitHub answered " + str(status[1:2]))
        while (await asyncio.wait_for(reader.readline(), 20)).strip():
            pass                           # skip the headers
        total = 0
        while True:
            data = await asyncio.wait_for(reader.read(1024), 20)
            if not data:
                return total
            total += len(data)
            if total > MAX_UPDATE_SIZE:
                raise ValueError("Update file is too big")
            sink(data)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


async def update_once():
    if time.gmtime()[0] < 2026:            # certificates need the right date
        ntptime.settime()
    parts = []
    await download("version.json", parts.append)
    new = json.loads(b"".join(parts))
    version, name = int(new["version"]), new["file"]

    if read_json("update_trial.json"):     # this version works: keep it
        remove("update_trial.json")
        remove("update_failed.json")
        print("Version", VERSION, "confirmed")
    if version <= VERSION:
        print("Up to date: version", VERSION)
        return
    failed = read_json("update_failed.json")
    if failed.get("version") == version and failed.get("count", 0) >= 3:
        print("Skipping version", version, "because it failed 3 times")
        return
    if "/" in name:
        raise ValueError("Bad update file name")

    print("Downloading version", version)
    digest = hashlib.sha256()
    with open("app_new.py", "wb") as f:
        def sink(data):
            digest.update(data)
            f.write(data)
        size = await download(name, sink)
    if size != new["size"] or binascii.hexlify(digest.digest()).decode() != new["sha256"]:
        remove("app_new.py")
        raise ValueError("Update file is damaged")

    # From here on, launcher.py can recover from a power cut at any point.
    remove("app_prev.py")
    with open("update_trial.json", "w") as f:
        json.dump({"version": version, "started": False}, f)
    os.rename("app.py", "app_prev.py")
    os.rename("app_new.py", "app.py")
    print("Restarting with version", version)
    await asyncio.sleep(1)
    machine.reset()


async def keep_updated():
    while True:
        # Not during Wi-Fi setup, so a restart cannot interrupt the user.
        while connecting or ap.active() or not sta.isconnected():
            await asyncio.sleep(2)
        await asyncio.sleep(5)
        try:
            await update_once()
            wait = UPDATE_HOURS * 3600
        except Exception as e:             # an update problem must not stop the relay
            print("Update check failed:", repr(e))
            wait = 30 if read_json("update_trial.json") else 600
        gc.collect()
        await asyncio.sleep(wait)


async def main():
    print("Version:", VERSION)
    print("State:", "ON" if is_on else "OFF")
    await asyncio.start_server(handle, "0.0.0.0", 80)
    asyncio.create_task(answer_dns())
    asyncio.create_task(watch_button())
    asyncio.create_task(keep_updated())
    await keep_wifi()


def start():
    asyncio.run(main())


if __name__ == "__main__":
    start()
