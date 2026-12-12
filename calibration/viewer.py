#!/usr/bin/env python3
"""Local page showing what the app sees and what the strip gets, side by side.

    python3 calibration/viewer.py --diag <receiver out dir> --wled <wled-ip> [--port 8800]

Open http://127.0.0.1:8800/ (binds to localhost only). It shows:
  - the last captured frame, if a dump arrived (control token `dump=1`; decoded from the app's NV12
    plane as BT.709 limited range and shown with the TV's gamma 2.4, so it is only a preview of the
    picture, not a colour reference),
    with the sampling band drawn on it;
  - the 311 zone colours the app computed (telemetry `zone_sample_hex`; set `zhex=1` so every zone is
    reported, refreshed every statsIntervalSec);
  - the 224 LED colours WLED is actually showing (its live view over the WebSocket, ~live). WLED's live
    view folds the white channel into R, G and B, so W shows as added grey.
The diag dir is the one calibration/diag-receiver.py writes to. Stdlib only.
"""
import argparse, base64, json, os, re, socket, struct, threading, time, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ap = argparse.ArgumentParser()
ap.add_argument("--diag", required=True)
ap.add_argument("--wled", required=True)
ap.add_argument("--port", type=int, default=8800)
ap.add_argument("--map-offset", type=int, default=249)
ap.add_argument("--zones", type=int, default=311)
args = ap.parse_args()

leds = {"t": 0, "v": []}

def wled_thread():
    while True:
        try:
            s = socket.create_connection((args.wled, 80), timeout=5)
            key = base64.b64encode(os.urandom(16)).decode()
            s.send(("GET /ws HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                    "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (args.wled, key)).encode())
            buf = b""
            while b"\r\n\r\n" not in buf:
                buf += s.recv(4096)
            buf = buf.split(b"\r\n\r\n", 1)[1]
            def send(t):
                d = t.encode(); m = os.urandom(4)
                s.send(bytes([0x81, 0x80 | len(d)]) + m + bytes(b ^ m[i % 4] for i, b in enumerate(d)))
            send('{"lv":true}')
            last_keep = time.time()
            while True:
                while len(buf) < 2: buf += s.recv(65536)
                op, ln, h = buf[0] & 15, buf[1] & 127, 2
                if ln == 126:
                    while len(buf) < 4: buf += s.recv(65536)
                    ln = struct.unpack(">H", buf[2:4])[0]; h = 4
                elif ln == 127:
                    while len(buf) < 10: buf += s.recv(65536)
                    ln = struct.unpack(">Q", buf[2:10])[0]; h = 10
                while len(buf) < h + ln: buf += s.recv(65536)
                d, buf = buf[h:h + ln], buf[h + ln:]
                if op == 2 and d[:1] == b"L":
                    off = 4 if d[1] == 2 else 2
                    px = d[off:]
                    leds["v"] = [list(px[i:i + 3]) for i in range(0, len(px) - 2, 3)]
                    leds["t"] = time.time()
                if time.time() - last_keep > 20:      # WLED stops the live view after a while
                    send('{"lv":true}'); last_keep = time.time()
        except Exception:
            time.sleep(2)

threading.Thread(target=wled_thread, daemon=True).start()

def png(w, h, rows):
    def chunk(t, d):
        c = t + d
        return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c) & 0xffffffff)
    raw = b"".join(b"\x00" + r for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))

frame_cache = {"mtime": 0, "png": None}

def frame_png():
    yp, cp = os.path.join(args.diag, "appframe_Y"), os.path.join(args.diag, "appframe_C")
    if not (os.path.exists(yp) and os.path.exists(cp)):
        return None
    mt = max(os.path.getmtime(yp), os.path.getmtime(cp))
    if mt == frame_cache["mtime"]:
        return frame_cache["png"]
    Y, C = open(yp, "rb").read(), open(cp, "rb").read()
    w = 960; h = len(Y) // w
    if h * w != len(Y) or len(C) < w * h // 2:
        return None
    # half resolution is plenty for a preview and keeps pure Python fast
    rows = []
    # Display as the TV does: BT.1886 (gamma 2.4) to linear, then encode for an sRGB monitor. Passing the
    # code values straight through showed near-black about 10x too bright (sRGB's linear toe), so the
    # preview looked washed out next to the OLED.
    def srgb(l): return 12.92 * l if l <= 0.0031308 else 1.055 * l ** (1 / 2.4) - 0.055
    disp = bytes(int(255 * srgb((i / 255) ** 2.4) + 0.5) for i in range(256))
    def cl(v): return disp[0 if v < 0 else 255 if v > 255 else int(v)]
    for y in range(0, h, 2):
        row = bytearray()
        cy = (y // 2) * w
        for x in range(0, w, 2):
            yy = (Y[y * w + x] - 16) * 1.164
            u = C[cy + x] - 128; v = C[cy + x + 1] - 128
            row += bytes((cl(yy + 1.793 * v), cl(yy - 0.213 * u - 0.533 * v), cl(yy + 2.112 * u)))
        rows.append(bytes(row))
    frame_cache.update(mtime=mt, png=png(w // 2, (h + 1) // 2, rows))
    return frame_cache["png"]

def state():
    out = {"zones": [], "zones_t": None, "leds": leds["v"], "leds_age": round(time.time() - leds["t"], 1),
           "frame_t": None, "info": "", "map_offset": args.map_offset, "zone_count": args.zones}
    try:
        d = json.load(open(os.path.join(args.diag, "latest.json")))
        out["zones_t"] = d.get("ts_utc")
        out["zones"] = [x.split("=")[1] for x in d.get("zone_sample_hex", [])]
        m = re.search(r"mapOffset=(\d+)", d.get("mapping", "") or "")
        if m: out["map_offset"] = int(m.group(1))
        out["zone_count"] = d.get("zone_count", args.zones)
        # Active picture inside letterbox/pillarbox bars (telemetry "bars"): the app slides its bands inside
        # it, so the band drawn on the frame must follow it. rows=0..0 means the row test is off (full height).
        b = re.search(r"rows=(\d+)\.\.(\d+) cols=(\d+)\.\.(\d+)", d.get("bars", "") or "")
        if b:
            t, bo, l, r = map(int, b.groups())
            if bo <= t: t, bo = 0, 540
            if r <= l: l, r = 0, 960
            out["active"] = [t / 540, bo / 540, l / 960, r / 960]
        out["info"] = " | ".join(str(d.get(k, "")) for k in ("version", "signal", "tuning"))
    except Exception as e:
        out["info"] = "no telemetry yet: %s" % e
    yp = os.path.join(args.diag, "appframe_Y")
    if os.path.exists(yp):
        out["frame_t"] = time.strftime("%H:%M:%S", time.localtime(os.path.getmtime(yp)))
    return out

PAGE = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Ambilight viewer</title>
<style>body{background:#111;color:#bbb;font:13px system-ui;margin:12px}canvas{display:block;margin:auto;background:#000}
#info{white-space:pre-wrap;font:11px monospace;margin-top:8px}#tip{position:fixed;background:#222;padding:4px 6px;border:1px solid #444;pointer-events:none;display:none;font:12px monospace}</style>
</head><body><canvas id="c" width="1280" height="820"></canvas><div id="info"></div><div id="tip"></div>
<script>
const cv=document.getElementById('c'),g=cv.getContext('2d'),tip=document.getElementById('tip');
let S=null,img=new Image(),imgT=null,hits=[];
// frame area and rings: inner ring = app zone colours, outer ring = WLED LED output
const FX=200,FY=150,FW=880,FH=495,BAND=0.08;
function geom(n){ // zone index -> rect along the frame edge, ring order: top L->R, right T->B, bottom R->L, left B->T
  const t=Math.round(n*100/311),r=Math.round(n*56/311),b=Math.round(n*99/311),l=n-t-r-b,out=[];
  for(let i=0;i<t;i++)out.push(['t',i/t,(i+1)/t]);for(let i=0;i<r;i++)out.push(['r',i/r,(i+1)/r]);
  for(let i=0;i<b;i++)out.push(['b',1-(i+1)/b,1-i/b]);for(let i=0;i<l;i++)out.push(['l',1-(i+1)/l,1-i/l]);return out;}
function rect(z,gap,th){const[e,a,b]=z;
  if(e=='t')return[FX+a*FW,FY-gap-th,(b-a)*FW,th];if(e=='b')return[FX+a*FW,FY+FH+gap,(b-a)*FW,th];
  if(e=='r')return[FX+FW+gap,FY+a*FH,th,(b-a)*FH];return[FX-gap-th,FY+a*FH,th,(b-a)*FH];}
function draw(){
  g.fillStyle='#000';g.fillRect(0,0,cv.width,cv.height);hits=[];
  if(img.complete&&img.naturalWidth){g.drawImage(img,FX,FY,FW,FH);
    // active picture (solid) and the inner edge of the sampling band (dashed); the band is 8% of the FULL
    // frame thick, measured inward from the active area's edges, as in ZoneEngine
    const A=(S&&S.active)||[0,1,0,1],ax=FX+A[2]*FW,ay=FY+A[0]*FH,aw=(A[3]-A[2])*FW,ah=(A[1]-A[0])*FH;
    g.strokeStyle='rgba(255,255,255,.5)';g.strokeRect(ax,ay,aw,ah);
    g.strokeStyle='rgba(255,255,255,.35)';g.setLineDash([4,4]);g.strokeRect(ax+FW*BAND,ay+FH*BAND,aw-2*FW*BAND,ah-2*FH*BAND);g.setLineDash([]);}
  else{g.fillStyle='#333';g.fillText('no frame dump yet: send the control token dump=1',FX+20,FY+20);}
  if(!S)return;const n=S.zone_count,G=geom(n);
  S.zones.forEach((h,i)=>{if(S.zones.length!=n)return;const r=rect(G[i],10,40);g.fillStyle=h;g.fillRect(...r);hits.push([r,'zone '+i+' '+G[i][0]+' '+h]);});
  // LED output: LED k shows zone (k+offset)%n; scaled x8 in a second band so dim values are visible
  S.leds.forEach((c,k)=>{const zi=(k+S.map_offset)%n,z=G[zi];const r=rect(z,60,40),r2=rect(z,110,40);
    g.fillStyle=`rgb(${c[0]},${c[1]},${c[2]})`;g.fillRect(...r);
    g.fillStyle=`rgb(${Math.min(255,c[0]*8)},${Math.min(255,c[1]*8)},${Math.min(255,c[2]*8)})`;g.fillRect(...r2);
    hits.push([r,'LED '+k+' (zone '+zi+') '+c.join(',')]);hits.push([r2,'LED '+k+' x8 '+c.join(',')]);});
  g.fillStyle='#888';g.fillText('inner: app zone colours (smoothed, before strip stage)   middle: LED output   outer: LED output x8',10,cv.height-8);
}
cv.onmousemove=e=>{const b=cv.getBoundingClientRect(),x=e.clientX-b.left,y=e.clientY-b.top;
  const h=hits.find(([r])=>x>=r[0]&&x<r[0]+r[2]&&y>=r[1]&&y<r[1]+r[3]);
  if(h){tip.style.display='block';tip.style.left=(e.clientX+12)+'px';tip.style.top=(e.clientY+12)+'px';tip.textContent=h[1];}else tip.style.display='none';};
async function tick(){try{S=await (await fetch('/state')).json();
  if(S.frame_t&&S.frame_t!=imgT){imgT=S.frame_t;img=new Image();img.onload=draw;img.src='/frame.png?'+Date.now();}
  document.getElementById('info').textContent='zones '+S.zones.length+' @ '+S.zones_t+'   LEDs age '+S.leds_age+' s   frame '+S.frame_t+'\n'+S.info;
  draw();}catch(e){}setTimeout(tick,300);}
tick();
</script></body></html>"""

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path == "/":
            body, ct = PAGE.encode(), "text/html; charset=utf-8"
        elif self.path == "/state":
            body, ct = json.dumps(state()).encode(), "application/json"
        elif self.path.startswith("/frame.png"):
            body, ct = frame_png(), "image/png"
            if body is None:
                self.send_response(404); self.end_headers(); return
        else:
            self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

print("http://127.0.0.1:%d/" % args.port, flush=True)
ThreadingHTTPServer(("127.0.0.1", args.port), H).serve_forever()
