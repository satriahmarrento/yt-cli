#!/usr/bin/env python3
"""Loopback web remote for the running ytra radio (phone-friendly controls)."""
import json
import re
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


PAGE = r"""<!doctype html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="dark">
<meta name="theme-color" content="#0b0d12">
<title>ytra</title>
<style>
:root {
  color-scheme: dark;
  --bg: oklch(12.5% 0.022 268);
  --surface: oklch(20% 0.028 268);
  --surface-hi: oklch(26% 0.032 268);
  --text: oklch(97% 0.008 250);
  --muted: oklch(76% 0.022 255);
  --faint: oklch(65% 0.02 255);
  --line: oklch(36% 0.028 265 / .7);
  --accent: oklch(84% 0.19 145);
  --accent-ink: oklch(20% 0.075 150);
  --danger: oklch(73% 0.17 22);
  --track: oklch(28% 0.022 265);
  --art: none;
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
html, body { min-height: 100%; }
body {
  margin: 0;
  min-height: 100dvh;
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  display: grid;
  place-items: center;
  overflow-x: hidden;
}
body::before {
  content: "";
  position: fixed;
  inset: 0;
  z-index: -2;
  background: var(--art) center / cover no-repeat;
  filter: blur(72px) saturate(1.25);
  opacity: .42;
  transform: scale(1.18);
}
body::after {
  content: "";
  position: fixed;
  inset: 0;
  z-index: -1;
  background: linear-gradient(180deg, oklch(11% 0.02 268 / .62) 0%, oklch(9% 0.02 268 / .93) 70%);
  pointer-events: none;
}
.player {
  width: min(100%, 430px);
  padding: max(20px, env(safe-area-inset-top)) 22px max(22px, env(safe-area-inset-bottom));
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.topbar { display: flex; align-items: center; gap: 9px; min-height: 24px; }
.brand { font-size: .95rem; font-weight: 700; letter-spacing: -.01em; }
.dot {
  width: 8px; height: 8px; border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 4px oklch(84% 0.19 145 / .16);
}
body.is-paused .dot { background: var(--muted); box-shadow: 0 0 0 4px oklch(76% 0.022 255 / .13); }
.status { margin-left: auto; color: var(--muted); font-size: .76rem; font-weight: 550; letter-spacing: .01em; }
.cover-wrap {
  position: relative;
  width: 100%;
  aspect-ratio: 1;
  border-radius: 26px;
  overflow: hidden;
  background: var(--surface);
  box-shadow: 0 24px 60px oklch(3% 0 0 / .55);
  display: grid;
  place-items: center;
}
.cover-fallback { position: absolute; inset: 0; display: grid; place-items: center; color: var(--faint); }
.cover-fallback svg { width: 34%; height: 34%; opacity: .55; }
.cover { position: relative; width: 100%; height: 100%; object-fit: cover; display: block; opacity: 0; transition: opacity .24s ease; }
.cover.loaded { opacity: 1; }
.gate {
  position: absolute; inset: 0; border: 0; padding: 24px;
  background: linear-gradient(180deg, oklch(10% 0.02 268 / .42), oklch(8% 0.02 268 / .82));
  color: var(--text); font: inherit; cursor: pointer;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 14px;
  text-align: center;
}
.gate.hidden { display: none; }
.gate:focus-visible { outline: 2px solid var(--accent); outline-offset: -4px; }
.gate-play {
  width: 70px; height: 70px; border-radius: 50%; background: var(--accent); color: var(--accent-ink);
  display: grid; place-items: center; box-shadow: 0 14px 34px oklch(3% 0 0 / .45);
}
.gate-play .icon { width: 30px; height: 30px; }
.gate strong { font-size: 1.05rem; font-weight: 700; display: block; }
.gate small { display: block; margin-top: 5px; color: var(--muted); font-size: .79rem; line-height: 1.35; }
#audio { display: none; }
.track { text-align: center; display: flex; flex-direction: column; gap: 5px; min-height: 72px; }
.title {
  margin: 0;
  font-size: 1.375rem;
  line-height: 1.24;
  font-weight: 720;
  letter-spacing: -.015em;
  text-wrap: balance;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.artist { margin: 0; color: var(--muted); font-size: .98rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.timeline { display: flex; flex-direction: column; gap: 8px; }
progress {
  --progress-bar-radius: 99px;
  appearance: none;
  inline-size: 100%;
  block-size: 6px;
  border: 0 solid;
  border-radius: var(--progress-bar-radius);
  overflow: clip;
  background: var(--track);
}
progress::-webkit-progress-bar { background: transparent; }
progress::-webkit-progress-value { background: var(--accent); border-radius: var(--progress-bar-radius); transition: inline-size .25s linear; }
progress::-moz-progress-bar { background: var(--accent); border-radius: var(--progress-bar-radius); transition: inline-size .25s linear; }
.times { display: flex; justify-content: space-between; color: var(--faint); font-size: .76rem; font-variant-numeric: tabular-nums; }
.transport { display: flex; justify-content: center; align-items: center; gap: 26px; }
.control {
  width: 58px; height: 58px; border: 0; border-radius: 50%;
  background: var(--surface-hi); color: var(--text);
  display: grid; place-items: center; cursor: pointer;
  transition: background-color .18s ease, color .18s ease;
}
.control:hover { background: oklch(31% 0.035 268); }
.control:focus-visible, .chip:focus-visible, #stop:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
#toggle { width: 76px; height: 76px; background: var(--accent); color: var(--accent-ink); }
#toggle:hover { background: oklch(88% 0.185 145); }
.icon { width: 26px; height: 26px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
#toggle .icon { width: 32px; height: 32px; }
.feedback { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.chip {
  min-height: 48px; padding: 0 10px; border: 1px solid var(--line); border-radius: 14px;
  background: transparent; color: var(--muted); font: inherit; font-size: .79rem; font-weight: 600;
  display: flex; align-items: center; justify-content: center; gap: 7px; cursor: pointer;
  transition: background-color .18s ease, color .18s ease, border-color .18s ease;
}
.chip .icon { width: 19px; height: 19px; }
.chip:hover { background: var(--surface); color: var(--text); }
#like:hover { color: oklch(84% 0.15 12); border-color: oklch(46% 0.1 12); }
#dislike:hover { color: oklch(82% 0.13 240); border-color: oklch(46% 0.09 240); }
#ban:hover { color: var(--danger); border-color: oklch(44% 0.11 22); }
.footer { display: flex; justify-content: center; }
#stop {
  border: 0; background: transparent; color: var(--faint);
  font: inherit; font-size: .78rem; padding: 9px 16px; border-radius: 10px; cursor: pointer;
  transition: background-color .18s ease, color .18s ease;
}
#stop:hover { color: var(--text); background: var(--surface); }
#stop.armed { color: var(--danger); background: oklch(24% 0.04 22); }
#toast {
  position: fixed; left: 50%; bottom: max(22px, env(safe-area-inset-bottom));
  transform: translate(-50%, 10px); opacity: 0; pointer-events: none;
  background: var(--surface-hi); color: var(--text); border: 1px solid var(--line);
  padding: 10px 16px; border-radius: 999px; font-size: .79rem; font-weight: 550;
  box-shadow: 0 12px 30px oklch(3% 0 0 / .45);
  transition: opacity .18s ease, transform .18s ease;
}
#toast.show { opacity: 1; transform: translate(-50%, 0); }
body.empty .transport button, body.empty .feedback button { opacity: .42; pointer-events: none; }
@media (prefers-reduced-motion: no-preference) {
  .control:active, .chip:active { transform: scale(.94); }
  .control, .chip { transition: background-color .18s ease, color .18s ease, border-color .18s ease, transform .12s ease; }
}
@media (min-width: 700px) and (min-height: 760px) {
  .player { gap: 22px; }
  .cover-wrap { border-radius: 30px; }
}
@media (max-height: 660px) {
  .player { gap: 14px; }
  .cover-wrap { max-width: 250px; margin: 0 auto; }
  .title { font-size: 1.2rem; }
}
</style>
</head>
<body>
<svg width="0" height="0" aria-hidden="true" focusable="false" style="position:absolute">
  <defs>
    <symbol id="i-prev" viewBox="0 0 24 24"><path d="M6 5v14M19 6l-9 6 9 6V6Z"/></symbol>
    <symbol id="i-next" viewBox="0 0 24 24"><path d="M18 5v14M5 6l9 6-9 6V6Z"/></symbol>
    <symbol id="i-play" viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5-11-6.5Z" fill="currentColor" stroke="none"/></symbol>
    <symbol id="i-pause" viewBox="0 0 24 24"><path d="M8 5h3v14H8zM13 5h3v14h-3z" fill="currentColor" stroke="none"/></symbol>
    <symbol id="i-heart" viewBox="0 0 24 24"><path d="M12 20s-7-4.35-7-10a4 4 0 0 1 7-2.65A4 4 0 0 1 19 10c0 5.65-7 10-7 10Z"/></symbol>
    <symbol id="i-thumb-down" viewBox="0 0 24 24"><path d="M17 14V4H8.5a2 2 0 0 0-2 1.5l-2 6A2 2 0 0 0 6.5 14H10l-1 4.5a1.8 1.8 0 0 0 3.2 1.2L17 14Zm0 0h3V4h-3"/></symbol>
    <symbol id="i-ban" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="m6 6 12 12"/></symbol>
    <symbol id="i-stop" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></symbol>
    <symbol id="i-note" viewBox="0 0 24 24"><path d="M9 18V6l10-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/></symbol>
  </defs>
</svg>

<main class="player">
  <header class="topbar">
    <span class="brand">ytra</span>
    <span class="dot" aria-hidden="true"></span>
    <span class="status" id="status">Memuat</span>
  </header>

  <div class="cover-wrap">
    <div class="cover-fallback" aria-hidden="true"><svg class="icon"><use href="#i-note"/></svg></div>
    <img class="cover" id="cover" alt="" width="512" height="512" decoding="async">
    <button class="gate" id="gate" type="button">
      <span class="gate-play"><svg class="icon"><use href="#i-play"/></svg></span>
      <span><strong>Putar di browser</strong><small>Sekali tap untuk memutar audio di halaman ini dan mengaktifkan kontrol notifikasi Chrome</small></span>
    </button>
  </div>

  <section class="track" aria-live="polite">
    <h1 class="title" id="title">Memuat…</h1>
    <p class="artist" id="artist"></p>
  </section>

  <section class="timeline" aria-label="Progres lagu">
    <progress id="progress" max="1" value="0" aria-label="Progres lagu"></progress>
    <div class="times"><time id="pos">0:00</time><time id="dur">0:00</time></div>
  </section>

  <section class="transport" aria-label="Kontrol pemutaran">
    <button class="control" id="prev" type="button" aria-label="Sebelumnya"><svg class="icon"><use href="#i-prev"/></svg></button>
    <button class="control" id="toggle" type="button" aria-label="Jeda"><svg class="icon"><use href="#i-pause"/></svg></button>
    <button class="control" id="next" type="button" aria-label="Berikutnya"><svg class="icon"><use href="#i-next"/></svg></button>
  </section>

  <section class="feedback" aria-label="Umpan balik">
    <button class="chip" id="like" type="button"><svg class="icon"><use href="#i-heart"/></svg><span>Like</span></button>
    <button class="chip" id="dislike" type="button"><svg class="icon"><use href="#i-thumb-down"/></svg><span>Dislike</span></button>
    <button class="chip" id="ban" type="button"><svg class="icon"><use href="#i-ban"/></svg><span>Ban</span></button>
  </section>

  <div class="footer"><button id="stop" type="button">Hentikan radio</button></div>
  <div id="toast" role="status" aria-live="polite"></div>
  <audio id="audio" preload="auto"></audio>
</main>

<script>
const $ = (id) => document.getElementById(id);
const fmt = (sec) => { sec = Math.max(0, Math.floor(Number(sec) || 0)); return Math.floor(sec / 60) + ":" + String(sec % 60).padStart(2, "0"); };
const audio = $("audio");
const ms = "mediaSession" in navigator ? navigator.mediaSession : null;

let busy = false, stopped = false, audioReady = false, audioTrackId = "";
let lastId = "", mediaTrackId = "", lastState = null, toastTimer, stopTimer;

function toast(msg) {
  $("toast").textContent = msg;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 1900);
}
function setIcon(button, symbol) {
  const use = button.querySelector("use");
  if (use) use.setAttribute("href", "#" + symbol);
}
async function fetchState() {
  try {
    const r = await fetch("/state", { cache: "no-store" });
    return await r.json();
  } catch (e) { return null; }
}

function syncAudio(s, forceSeek) {
  if (!audioReady || !s || !s.id) return;
  const paused = Boolean(s.paused);
  if (s.id !== audioTrackId) {
    audioTrackId = s.id;
    const seekTo = Number(s.position) || 0;
    const wantPlay = !paused;
    audio.src = "/stream/" + encodeURIComponent(s.id);
    audio.load();
    audio.addEventListener("loadedmetadata", () => {
      if (seekTo > 0 && (!audio.duration || seekTo < audio.duration - 0.5)) {
        try { audio.currentTime = seekTo; } catch (e) {}
      }
      if (wantPlay) audio.play().catch(() => {});
    }, { once: true });
    return;
  }
  if (forceSeek) {
    const pos = Number(s.position) || 0;
    if (pos > 0 && (!audio.duration || pos < audio.duration - 0.5)) {
      try { audio.currentTime = pos; } catch (e) {}
    }
  }
  if (paused) {
    if (!audio.paused) audio.pause();
  } else {
    if (audio.paused) audio.play().catch(() => {});
    const pos = Number(s.position) || 0;
    if (audio.duration && Math.abs(audio.currentTime - pos) > 3) {
      try { audio.currentTime = Math.min(pos, Math.max(0, audio.duration - 0.2)); } catch (e) {}
    }
  }
}

async function enableBrowserAudio() {
  if (audioReady || stopped) return;
  const s = lastState || await fetchState();
  if (!s || !s.id) { toast("Belum ada lagu yang diputar"); return; }
  try { await fetch("/action/browser-audio", { cache: "no-store" }); } catch (e) {}
  audioReady = true;
  $("gate").classList.add("hidden");
  syncAudio(s, true);
  audio.play().catch(() => {});
  refresh();
}

async function act(name) {
  if (busy || stopped) return;
  busy = true;
  try {
    const r = await fetch("/action/" + name, { cache: "no-store" });
    const j = await r.json();
    if (j && j.message) toast(j.message);
    if (name === "stop" && j && j.ok !== false) {
      stopped = true;
      audioReady = false;
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      audioTrackId = "";
      if (ms) { ms.metadata = null; ms.playbackState = "none"; }
      $("status").textContent = "Berhenti";
      $("title").textContent = "Radio dihentikan";
      $("artist").textContent = "";
      document.body.classList.add("empty");
    } else {
      await refresh();
    }
  } catch (e) { toast("Koneksi terputus"); }
  setTimeout(() => { busy = false; }, 140);
}

function updateArtwork(id) {
  if (id === lastId) return;
  lastId = id;
  const cover = $("cover");
  if (!id) {
    cover.removeAttribute("src");
    cover.classList.remove("loaded");
    document.documentElement.style.setProperty("--art", "none");
    return;
  }
  const src = "/art/" + encodeURIComponent(id) + ".jpg";
  document.documentElement.style.setProperty("--art", 'url("' + src + '")');
  cover.classList.remove("loaded");
  cover.onload = () => cover.classList.add("loaded");
  cover.onerror = () => cover.classList.remove("loaded");
  cover.src = src;
}

async function refresh() {
  if (stopped) return;
  const s = await fetchState();
  if (!s) return;
  lastState = s;
  const paused = Boolean(s.paused);
  $("title").textContent = s.title || "Tidak ada lagu";
  $("artist").textContent = s.artist || "";
  $("status").textContent = paused ? "Dijeda" : "Memutar";
  $("toggle").setAttribute("aria-label", paused ? "Putar" : "Jeda");
  setIcon($("toggle"), paused ? "i-play" : "i-pause");
  document.body.classList.toggle("is-paused", paused);
  document.body.classList.toggle("empty", !s.id);
  document.title = s.title ? s.title + " · ytra" : "ytra";
  updateArtwork(s.id || "");
  syncAudio(s, false);

  const duration = Number(s.duration) || 0;
  const position = Number(s.position) || 0;
  $("progress").value = duration > 0 ? Math.min(1, Math.max(0, position / duration)) : 0;
  $("pos").textContent = fmt(position);
  $("dur").textContent = fmt(duration);

  if (ms && audioReady) {
    if (s.id && s.id !== mediaTrackId && typeof MediaMetadata !== "undefined") {
      mediaTrackId = s.id;
      const art = location.origin + "/art/" + encodeURIComponent(s.id) + ".jpg";
      ms.metadata = new MediaMetadata({
        title: s.title || "ytra",
        artist: s.artist || "",
        album: "ytra",
        artwork: [{ src: art, sizes: "512x512", type: "image/jpeg" }]
      });
    }
    ms.playbackState = paused ? "paused" : "playing";
    if (duration > 0 && position <= duration) {
      try { ms.setPositionState({ duration, position, playbackRate: 1 }); } catch (e) {}
    }
  }
}

function requireAudio(then) {
  if (!audioReady) { enableBrowserAudio(); return; }
  then();
}

if (ms) {
  const bind = (action, handler) => { try { ms.setActionHandler(action, handler); } catch (e) {} };
  bind("play", () => requireAudio(() => { audio.play().catch(() => {}); act("play"); }));
  bind("pause", () => requireAudio(() => { audio.pause(); act("pause"); }));
  bind("previoustrack", () => requireAudio(() => act("prev")));
  bind("nexttrack", () => requireAudio(() => act("next")));
  bind("stop", () => act("stop"));
}

$("gate").onclick = enableBrowserAudio;
$("prev").onclick = () => requireAudio(() => act("prev"));
$("toggle").onclick = () => requireAudio(() => act("toggle"));
$("next").onclick = () => requireAudio(() => act("next"));
$("like").onclick = () => act("like");
$("dislike").onclick = () => act("dislike");
$("ban").onclick = () => act("ban");
$("stop").onclick = () => {
  const btn = $("stop");
  if (!btn.classList.contains("armed")) {
    btn.classList.add("armed");
    btn.textContent = "Tekan lagi untuk berhenti";
    toast("Tekan lagi untuk menghentikan radio");
    clearTimeout(stopTimer);
    stopTimer = setTimeout(() => { btn.classList.remove("armed"); btn.textContent = "Hentikan radio"; }, 3200);
    return;
  }
  clearTimeout(stopTimer);
  btn.classList.remove("armed");
  act("stop");
};
audio.addEventListener("ended", () => refresh());
audio.addEventListener("error", () => { if (audioReady) toast("Gagal memuat audio di browser"); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
refresh();
setInterval(refresh, 1000);
</script>
</body>
</html>
"""

ACTIONS = {"toggle", "play", "pause", "next", "prev", "like", "dislike", "skip", "ban", "stop", "browser-audio"}
ART_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
ART_CACHE = {}
ART_LOCK = threading.Lock()


def fetch_art(video_id):
    if not ART_RE.match(video_id):
        return None
    with ART_LOCK:
        cached = ART_CACHE.get(video_id)
    if cached is not None:
        return cached
    for name in ("maxresdefault.jpg", "mqdefault.jpg"):
        url = f"https://i.ytimg.com/vi/{video_id}/{name}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = resp.read()
            if data and len(data) > 500:
                with ART_LOCK:
                    ART_CACHE[video_id] = data
                return data
        except Exception:
            continue
    with ART_LOCK:
        ART_CACHE[video_id] = None
    return None


def start_server(controller, host="127.0.0.1", port=8765, resolver=None):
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

        def _proxy_stream(self, video_id):
            """Relay real audio to the browser so Chrome creates a media session."""
            if resolver is None or not ART_RE.match(video_id):
                self._send(404, "not found", "text/plain; charset=utf-8")
                return
            try:
                url, _meta = resolver(video_id)
            except Exception:
                url = None
            if not url:
                self._send(404, "no stream", "text/plain; charset=utf-8")
                return
            headers = {"User-Agent": "Mozilla/5.0", "Accept": "*/*"}
            rng = self.headers.get("Range")
            if rng:
                headers["Range"] = rng
            try:
                req = urllib.request.Request(url, headers=headers)
                upstream = urllib.request.urlopen(req, timeout=25)
            except urllib.error.HTTPError as exc:
                self._send(exc.code, "upstream error", "text/plain; charset=utf-8")
                return
            except Exception:
                self._send(502, "upstream unreachable", "text/plain; charset=utf-8")
                return
            try:
                with upstream:
                    self.send_response(upstream.status)
                    self.send_header("Content-Type",
                                     upstream.headers.get("Content-Type", "audio/webm"))
                    length = upstream.headers.get("Content-Length")
                    if length:
                        self.send_header("Content-Length", length)
                    crange = upstream.headers.get("Content-Range")
                    if crange:
                        self.send_header("Content-Range", crange)
                    self.send_header("Accept-Ranges",
                                     upstream.headers.get("Accept-Ranges", "bytes"))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    while True:
                        chunk = upstream.read(64 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            try:
                if path == "/":
                    self._send(200, PAGE, "text/html; charset=utf-8")
                elif path == "/state":
                    self._send(200, json.dumps(controller.state()),
                               "application/json; charset=utf-8")
                elif path.startswith("/stream/"):
                    self._proxy_stream(path[len("/stream/"):])
                elif path.startswith("/art/"):
                    video_id = path[5:]
                    if video_id.endswith(".jpg"):
                        video_id = video_id[:-4]
                    data = fetch_art(video_id)
                    if data:
                        self._send(200, data, "image/jpeg")
                    else:
                        self._send(404, "no artwork", "text/plain; charset=utf-8")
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
