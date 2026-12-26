#!/usr/bin/env python3
"""Loopback web remote for the running ytra radio (phone-friendly controls)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#111315">
<meta name="mobile-web-app-capable" content="yes">
<title>ytra remote</title>
<style>
:root { color-scheme: dark; }
* { -webkit-tap-highlight-color: transparent; }
body { margin:0; font-family: system-ui, -apple-system, sans-serif; background:#111315; color:#f5f5f5; min-height:100vh; display:flex; align-items:center; justify-content:center; }
main { width:min(100%,420px); padding:24px; box-sizing:border-box; }
.title { font-size:24px; font-weight:700; line-height:1.25; margin:0 0 6px; }
.artist { color:#9aa3ad; font-size:16px; margin:0 0 22px; min-height:20px; }
.progress { height:6px; background:#2a2f36; border-radius:99px; overflow:hidden; }
.bar { height:100%; width:0; background:linear-gradient(90deg,#1db954,#57e389); transition:width .25s linear; }
.times { display:flex; justify-content:space-between; color:#7e8791; font-size:12px; margin-top:6px; }
.controls { display:flex; justify-content:center; align-items:center; gap:18px; margin-top:30px; }
button { border:0; background:#22272e; color:#f5f5f5; width:60px; height:60px; border-radius:50%; font-size:24px; display:flex; align-items:center; justify-content:center; cursor:pointer; user-select:none; }
button:active { transform:scale(.94); }
#toggle { width:76px; height:76px; font-size:30px; background:#1db954; color:#07130b; }
.feedback { display:flex; justify-content:center; gap:14px; margin-top:22px; }
.feedback button { width:56px; height:56px; font-size:22px; }
.stop { display:block; margin:24px auto 4px; width:auto; height:40px; border-radius:99px; padding:0 20px; font-size:14px; background:#2a2f36; }
#toast { min-height:20px; text-align:center; color:#9aa3ad; font-size:13px; margin-top:12px; }
</style>
</head>
<body>
<main>
  <h1 class="title" id="title">Memuat…</h1>
  <p class="artist" id="artist"></p>
  <div class="progress"><div class="bar" id="bar"></div></div>
  <div class="times"><span id="pos">0:00</span><span id="dur">0:00</span></div>
  <div class="controls">
    <button id="prev" aria-label="Previous">⏮</button>
    <button id="toggle" aria-label="Pause atau play">⏸</button>
    <button id="next" aria-label="Next">⏭</button>
  </div>
  <div class="feedback">
    <button id="like" aria-label="Like">❤</button>
    <button id="dislike" aria-label="Dislike">👎</button>
    <button id="ban" aria-label="Ban">🚫</button>
  </div>
  <button class="stop" id="stop">⏹ Stop</button>
  <div id="toast"></div>
</main>
<script>
const $ = id => document.getElementById(id);
function fmt(sec) { sec = Math.max(0, Math.floor(sec || 0)); return Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0"); }
let busy = false, toastTimer;
function toast(msg) { $("toast").textContent = msg; clearTimeout(toastTimer); toastTimer = setTimeout(() => { $("toast").textContent = ""; }, 1800); }
async function act(name) {
  if (busy) return;
  busy = true;
  try {
    const r = await fetch("/action/" + name, { cache: "no-store" });
    const j = await r.json();
    if (j && j.message) toast(j.message);
    await refresh();
  } catch (e) { toast("Koneksi terputus"); }
  setTimeout(() => { busy = false; }, 150);
}
async function refresh() {
  try {
    const r = await fetch("/state", { cache: "no-store" });
    const s = await r.json();
    $("title").textContent = s.title || "Tidak ada lagu";
    $("artist").textContent = s.artist || "";
    $("toggle").textContent = s.paused ? "▶" : "⏸";
    $("pos").textContent = fmt(s.position);
    $("dur").textContent = fmt(s.duration);
    $("bar").style.width = s.duration > 0 ? Math.min(100, (s.position / s.duration) * 100) + "%" : "0%";
  } catch (e) {}
}
$("prev").onclick = () => act("prev");
$("toggle").onclick = () => act("toggle");
$("next").onclick = () => act("next");
$("like").onclick = () => act("like");
$("dislike").onclick = () => act("dislike");
$("ban").onclick = () => act("ban");
$("stop").onclick = () => { if (confirm("Stop ytra?")) act("stop"); };
refresh();
setInterval(refresh, 1000);
</script>
</body>
</html>
"""

ACTIONS = {"toggle", "next", "prev", "like", "dislike", "skip", "ban", "stop"}


def start_server(controller, host="127.0.0.1", port=8765):
    """Start the loopback controller; falls back to a random free port."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _send(self, code, body, ctype):
            if isinstance(body, str):
                body = body.encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            try:
                if path == "/":
                    self._send(200, PAGE, "text/html; charset=utf-8")
                elif path == "/state":
                    self._send(200, json.dumps(controller.state()),
                               "application/json; charset=utf-8")
                elif path.startswith("/action/"):
                    name = path[len("/action/"):]
                    if name not in ACTIONS:
                        self._send(404, json.dumps({"ok": False, "message": "aksi tidak dikenal"}),
                                   "application/json; charset=utf-8")
                        return
                    try:
                        result = controller.action(name)
                    except Exception as exc:
                        result = {"ok": False, "message": str(exc)}
                    self._send(200, json.dumps(result or {"ok": True}),
                               "application/json; charset=utf-8")
                else:
                    self._send(404, "not found", "text/plain; charset=utf-8")
            except Exception as exc:
                self._send(500, "error: " + str(exc), "text/plain; charset=utf-8")

    try:
        server = ThreadingHTTPServer((host, port), Handler)
    except OSError:
        server = ThreadingHTTPServer((host, 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
