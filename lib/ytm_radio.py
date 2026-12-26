#!/usr/bin/env python3
"""YouTube Music radio: prefetched streams, titles on screen, like/dislike keys.

Why the prefetch: mpv's ytdl hook runs yt-dlp per track (~5s on Termux) before
audio starts, which is the "always buffering" symptom. URLs are resolved ahead
of time and appended to a single mpv over IPC instead.

Keys (active while playing):
    L  like        D  dislike        B  ban
"""

import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ytm_preferences as prefs  # noqa: E402  (local module in ~/.config/ytfzf/lib)

CONFIG_DIR = os.path.expanduser("~/.config/ytfzf")
LIB_DIR = os.path.dirname(os.path.abspath(__file__))
LOCK_PATH = os.path.join(CONFIG_DIR, "radio.lock")
IPC_PATH = os.path.join(CONFIG_DIR, "radio.sock")
CACHE_PATH = os.path.join(CONFIG_DIR, "url_cache.json")
VISITOR_PATH = os.path.join(CONFIG_DIR, "visitor.json")
CURRENT_PATH = os.path.join(CONFIG_DIR, "current.json")
KEYS_PATH = os.path.join(CONFIG_DIR, "radio-keys.conf")
FEEDBACK = os.path.join(LIB_DIR, "feedback.sh")

CACHE_TTL = 900
VISITOR_TTL = 7 * 86400
CLIENT_VERSION = "1.20261117.06.00"
USER_AGENT = ("Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36")
FORMATS = ["251", "140", "250", "249", "234", "233", "139"]
PREFETCH_AHEAD = 3
CACHE_LOCK = threading.Lock()
MOOD_RE = re.compile(r"^(lofi|chill|hiphop|hip hop|rock|jazz|pop|rap|mood|mix)(\s|$)", re.I)

# VisionOS needs no JS player and returns direct audio URLs in one request.
# YouTube demands a visitorData token or it answers LOGIN_REQUIRED.
PLAYER_URL = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
PAGE_URL = "https://www.youtube.com/"
PLAYER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/26.0 Safari/605.1.15")
PLAYER_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": PLAYER_UA,
    "X-YouTube-Client-Name": "101",
    "X-YouTube-Client-Version": "1.02",
}
PLAYER_CONTEXT = {"client": {
    "clientName": "VISIONOS", "clientVersion": "1.02",
    "deviceMake": "Apple", "deviceModel": "RealityDevice17,1",
    "userAgent": PLAYER_UA, "osName": "visionOS", "osVersion": "26.5.23O471",
    "hl": "en", "gl": "US",
}}
_VISITOR = {"value": None}
_VISITOR_LOCK = threading.Lock()


# ------------------------------------------------------------------ YTM data

def fetch_queue(seed_id, limit=20):
    """Return [{id,title,artist,duration}] starting with the seed."""
    try:
        from urllib.request import Request, urlopen
    except Exception:
        return []

    try:
        payload = {
            "context": {"client": {"clientName": "WEB_REMIX",
                                   "clientVersion": CLIENT_VERSION,
                                   "hl": "en", "gl": "US"}},
            "videoId": seed_id,
            "playlistId": "RDAMVM" + seed_id,
        }
        req = Request("https://music.youtube.com/youtubei/v1/next",
                      data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json",
                               "User-Agent": USER_AGENT})
        with urlopen(req, timeout=20) as resp:
            data = json.load(resp)
    except Exception:
        return []

    rows = []

    def walk(node):
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return
        panel = node.get("playlistPanelVideoRenderer")
        if panel:
            vid = panel.get("videoId")
            title = "".join(r.get("text", "") for r in (panel.get("title", {}).get("runs") or []))
            artist = "".join(r.get("text", "") for r in
                             (panel.get("shortBylineText", {}).get("runs") or []))
            length = "".join(r.get("text", "") for r in
                             (panel.get("lengthText", {}).get("runs") or []))
            if vid:
                rows.append({"id": vid, "title": title, "artist": artist,
                             "duration": length})
        for value in node.values():
            walk(value)

    walk(data)
    seen, queue = set(), []
    for row in rows:
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        queue.append(row)
        if len(queue) >= limit:
            break
    return queue


# -------------------------------------------------------------- media lookup

def _cache_load():
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _cache_store(video_id, url, meta=None):
    try:
        with CACHE_LOCK:
            now = time.time()
            data = {k: v for k, v in _cache_load().items()
                    if isinstance(v, dict) and now - v.get("ts", 0) < CACHE_TTL}
            entry = {"url": url, "ts": now}
            for key in ("title", "artist"):
                if meta and meta.get(key):
                    entry[key] = meta[key]
            data[video_id] = entry
            tmp = CACHE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            os.replace(tmp, CACHE_PATH)
    except Exception:
        pass


def get_visitor(force=False):
    """Cached anonymous visitorData token; fetched from the homepage if absent."""
    with _VISITOR_LOCK:
        if not force and _VISITOR["value"]:
            return _VISITOR["value"]
        if not force:
            try:
                with open(VISITOR_PATH, "r", encoding="utf-8") as handle:
                    saved = json.load(handle)
                if (time.time() - saved.get("ts", 0) < VISITOR_TTL
                        and saved.get("value")):
                    _VISITOR["value"] = saved["value"]
                    return _VISITOR["value"]
            except Exception:
                pass
        value = None
        try:
            req = Request(PAGE_URL, headers={"User-Agent": PLAYER_UA,
                                             "Accept-Language": "en-US,en;q=0.9"})
            with urlopen(req, timeout=8) as resp:
                html = resp.read().decode("utf-8", "ignore")
            match = re.search(r'"visitorData":"([^"]+)"', html)
            value = match.group(1) if match else None
        except Exception:
            value = None
        if value:
            _VISITOR["value"] = value
            try:
                os.makedirs(CONFIG_DIR, exist_ok=True)
                tmp = VISITOR_PATH + ".tmp"
                with open(tmp, "w", encoding="utf-8") as handle:
                    json.dump({"value": value, "ts": time.time()}, handle)
                os.replace(tmp, VISITOR_PATH)
            except Exception:
                pass
        return value


def resolve_innertube(video_id):
    """Return (best audio URL, metadata) from the player API (~0.2s, no yt-dlp)."""
    for attempt in (0, 1):
        visitor = get_visitor(force=attempt == 1)
        if not visitor:
            continue
        client = dict(PLAYER_CONTEXT["client"], visitorData=visitor)
        payload = {"context": {"client": client}, "videoId": video_id,
                   "contentCheckOk": True, "racyCheckOk": True}
        try:
            req = Request(PLAYER_URL, data=json.dumps(payload).encode(),
                          headers=PLAYER_HEADERS)
            with urlopen(req, timeout=8) as resp:
                data = json.load(resp)
        except Exception:
            continue
        fmts = (data.get("streamingData") or {}).get("adaptiveFormats") or []
        audio = [f for f in fmts
                 if (f.get("mimeType") or "").startswith("audio") and f.get("url")]
        if audio:
            # Highest bitrate = Opus 251 / AAC 140, the best YT offers this client.
            audio.sort(key=lambda f: int(f.get("bitrate", 0) or 0), reverse=True)
            details = data.get("videoDetails") or {}
            meta = {"title": details.get("title", ""),
                    "artist": details.get("author", ""),
                    "duration": details.get("lengthSeconds", "")}
            return audio[0]["url"], meta
        status = (data.get("playabilityStatus") or {}).get("status")
        if status != "LOGIN_REQUIRED":
            return None, {}
    return None, {}


def resolve_ytdlp(video_id):
    for fmt in FORMATS:
        args = [shutil.which("yt-dlp") or "yt-dlp", "-f", fmt, "-g",
                "--no-warnings", "--no-playlist",
                "https://www.youtube.com/watch?v=" + video_id]
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=45)
        except Exception:
            continue
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("http"):
                return line
    return None


def resolve_track(video_id):
    """Return (url, metadata) using cache, then player API, then yt-dlp."""
    with CACHE_LOCK:
        cached = _cache_load().get(video_id)
    if cached and time.time() - cached.get("ts", 0) < CACHE_TTL and cached.get("url"):
        return cached["url"], cached

    url, meta = resolve_innertube(video_id)
    if not url:
        url, meta = resolve_ytdlp(video_id), {}
    if url:
        _cache_store(video_id, url, meta)
    return url, meta


def resolve_url(video_id):
    return resolve_track(video_id)[0]


# --------------------------------------------------------------------- mpv

def build_keys_conf():
    """Merge the user's key bindings with our feedback keys."""
    lines = []
    user_conf = os.path.expanduser("~/.config/mpv/input.conf")
    if os.path.exists(user_conf):
        try:
            with open(user_conf, "r", encoding="utf-8") as handle:
                lines.append(handle.read())
        except Exception:
            pass
    if os.path.exists(FEEDBACK):
        quoted = shlex.quote(FEEDBACK)
        lines.append("\n# ytm radio feedback (y=like x=dislike b=ban)\n")
        lines.append(f"y run {quoted} like\n")
        lines.append(f"x run {quoted} dislike\n")
        lines.append(f"b run {quoted} ban\n")
    try:
        with open(KEYS_PATH, "w", encoding="utf-8") as handle:
            handle.write("".join(lines))
    except Exception:
        return None
    return KEYS_PATH


class Mpv:
    def __init__(self, keys_conf):
        env_ao = os.environ.get("YTR_AO") or ""
        if os.path.exists(IPC_PATH):
            try:
                os.unlink(IPC_PATH)
            except OSError:
                pass

        cmd = [shutil.which("mpv") or "mpv",
               "--no-video", "--idle=yes", "--no-resume-playback",
               "--volume=75", "--cache=yes", "--cache-secs=5",
               "--demuxer-readahead-secs=10", "--network-timeout=20",
               "--input-ipc-server=" + IPC_PATH, "--input-terminal=yes",
               "--term-playing-msg=▶ ${media-title}"]
        if keys_conf:
            cmd.append("--input-conf=" + keys_conf)
        if env_ao:
            cmd.insert(1, "--ao=" + env_ao)

        self.proc = subprocess.Popen(cmd)
        self.lock = threading.Lock()
        _write_lock(os.getpid(), self.proc.pid)

        for _ in range(250):
            if os.path.exists(IPC_PATH):
                break
            time.sleep(0.02)
        self.sock = self._connect()

    @staticmethod
    def _connect(timeout=10.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(5)
                sock.connect(IPC_PATH)
                return sock
            except OSError:
                time.sleep(0.05)
        return None

    def command(self, *args):
        return self._send(self.sock, *args)

    def _send(self, sock, *args):
        if sock is None:
            return False
        try:
            with self.lock:
                sock.sendall((json.dumps({"command": list(args)}) + "\n").encode())
            return True
        except OSError:
            return False

    def query(self, sock, prop):
        if sock is None:
            return None
        try:
            with self.lock:
                sock.sendall((json.dumps({"command": ["get_property", prop],
                                          "request_id": 1}) + "\n").encode())
                deadline = time.time() + 5
                buf = b""
                while time.time() < deadline:
                    chunk = sock.recv(65536)
                    if not chunk:
                        return None
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            msg = json.loads(line.decode())
                        except Exception:
                            continue
                        if msg.get("request_id") == 1:
                            return msg.get("data")
        except Exception:
            return None
        return None

    def play(self, url, label):
        return self.command("loadfile", url, "replace", -1,
                            {"force-media-title": label})

    def append(self, url, label):
        return self.command("loadfile", url, "append", -1,
                            {"force-media-title": label})

    def wait(self):
        return self.proc.wait()

    def terminate(self):
        if self.proc.poll() is not None:
            return
        try:
            self.proc.terminate()
            self.proc.wait(timeout=3)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


# ------------------------------------------------------------- bookkeeping

def _write_lock(wrapper_pid, mpv_pid):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(LOCK_PATH, "w", encoding="utf-8") as handle:
            json.dump({"wrapper": wrapper_pid, "mpv": mpv_pid}, handle)
    except Exception:
        pass


def _kill_pid(pid):
    if not pid:
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    for _ in range(20):
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def _kill_stale_mpv():
    marker = IPC_PATH.encode()
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == os.getpid():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                cmdline = handle.read()
        except Exception:
            continue
        if marker in cmdline and b"mpv" in cmdline:
            _kill_pid(pid)


def acquire_single_instance():
    old = {}
    try:
        with open(LOCK_PATH, "r", encoding="utf-8") as handle:
            raw = (handle.read() or "").strip()
        if raw:
            parsed = json.loads(raw)
            old = parsed if isinstance(parsed, dict) else {"wrapper": parsed}
    except Exception:
        old = {}
    for key in ("mpv", "wrapper"):
        pid = old.get(key)
        if pid and pid != os.getpid():
            _kill_pid(pid)
    _kill_stale_mpv()
    _write_lock(os.getpid(), None)


def release_single_instance():
    try:
        os.unlink(LOCK_PATH)
    except OSError:
        pass


def write_current(track):
    try:
        tmp = CURRENT_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(track, handle, ensure_ascii=False)
        os.replace(tmp, CURRENT_PATH)
    except Exception:
        pass


def log_play(track):
    try:
        subprocess.run([sys.executable, os.path.join(LIB_DIR, "ytm_preferences.py"),
                        "log", "play", track["id"], track.get("title", ""),
                        track.get("artist", "")],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=10)
    except Exception:
        pass


def label_for(track):
    title = track.get("title") or track["id"]
    artist = track.get("artist") or ""
    return f"{title} — {artist}" if artist else title


# --------------------------------------------------------------------- main

def seed_from_query(query):
    """Exact-first for song queries, smart-ranked seed for mood/genre queries."""
    if MOOD_RE.match(query):
        seed = prefs.pick_seed(query)
        if not seed:
            print("Tidak ada hasil untuk: " + query, file=sys.stderr)
        return seed, None
    try:
        rows = prefs.search(query)
    except Exception:
        rows = []
    if not rows:
        print("Tidak ada hasil untuk: " + query, file=sys.stderr)
        return None, None
    row = rows[0]
    write_current({"id": row["id"], "title": row.get("title", ""),
                   "artist": row.get("artist", ""), "duration": ""})
    return row["id"], row


def main():
    args = sys.argv[1:]
    if not args:
        print("usage: ytm_radio.py SEED_ID [LIMIT] | --query QUERY", file=sys.stderr)
        return 2

    # Warm the visitor token in parallel with the search so the first player
    # request can fire the moment the seed id is known.
    threading.Thread(target=get_visitor, daemon=True).start()

    exact_row = None
    if args[0] == "--query":
        query = " ".join(args[1:]).strip()
        if not query:
            print("usage: ytra <judul lagu>", file=sys.stderr)
            return 2
        seed_id, exact_row = seed_from_query(query)
        if not seed_id:
            return 1
        limit = 20
    else:
        seed_id = args[0]
        limit = int(args[1]) if len(args) > 1 else 20
    player = None

    def _shutdown(signum, frame):
        raise SystemExit(0)

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(sig, _shutdown)
        except Exception:
            pass

    acquire_single_instance()
    try:
        # Start the slow queue fetch and the first URL lookup concurrently,
        # and bring mpv up while both are in flight.
        queue_box = {}

        def load_queue():
            try:
                queue_box["rows"] = fetch_queue(seed_id, limit)
            except Exception:
                queue_box["rows"] = []

        tq = threading.Thread(target=load_queue, daemon=True)
        tq.start()

        url_box = {}

        def resolve_first():
            try:
                url, meta = resolve_track(seed_id)
                url_box["url"] = url
                url_box["meta"] = meta
            except Exception:
                url_box["url"] = None
                url_box["meta"] = {}

        tr = threading.Thread(target=resolve_first, daemon=True)
        tr.start()

        player = Mpv(build_keys_conf())
        if player.sock is None:
            print("Gagal terhubung ke mpv.", file=sys.stderr)
            return 1

        tr.join()
        first_url = url_box.get("url")
        if not first_url:
            print("Gagal resolve stream.", file=sys.stderr)
            return 1

        first = None
        if exact_row is not None:
            first = {"id": seed_id, "title": exact_row.get("title", ""),
                     "artist": exact_row.get("artist", ""), "duration": ""}
        if first is None:
            try:
                with open(CURRENT_PATH, "r", encoding="utf-8") as handle:
                    current = json.load(handle)
                if current.get("id") == seed_id:
                    first = current
            except Exception:
                pass
        if first is None:
            meta = url_box.get("meta") or {}
            first = {"id": seed_id, "title": meta.get("title", ""),
                     "artist": meta.get("artist", ""),
                     "duration": meta.get("duration", "")}

        print("Tekan: y = like   x = dislike   b = ban   q = keluar", flush=True)
        player.play(first_url, label_for(first))
        entries = [first]

        # Prefetch ahead so a track never starts by waiting on yt-dlp.
        ready = []
        ready_lock = threading.Lock()

        def prefetch(tail):
            for track in tail:
                if player.proc.poll() is not None:
                    break
                while True:
                    with ready_lock:
                        pending = len(ready)
                    if pending < PREFETCH_AHEAD or player.proc.poll() is not None:
                        break
                    time.sleep(0.2)
                url = resolve_url(track["id"])
                if url:
                    with ready_lock:
                        ready.append((track, url))

        def feeder(tail):
            threading.Thread(target=prefetch, args=(tail,), daemon=True).start()
            sent = 0
            while player.proc.poll() is None:
                item = None
                with ready_lock:
                    if ready:
                        item = ready.pop(0)
                if item is None:
                    time.sleep(0.2)
                    continue
                track, url = item
                if player.append(url, label_for(track)):
                    entries.append(track)
                    sent += 1
                if sent >= len(tail):
                    break
            # Everything queued: stay alive while mpv plays the rest.

        def start_queue():
            tq.join()
            qrows = queue_box.get("rows") or []
            queue = qrows if qrows else [first]
            queue = [row for row in queue if row.get("id") != seed_id]
            queue.insert(0, first)
            if len(queue) > 1:
                # Remove seed/near-duplicates from the shuffle and keep it first.
                queue = [first] + [row for row in queue[1:] if row.get("id") != seed_id][:limit - 1]
            if not first.get("title"):
                seed_row = next((r for r in qrows if r.get("id") == seed_id), None)
                if seed_row:
                    for key in ("title", "artist", "duration"):
                        first[key] = seed_row.get(key, "")
                    if player.proc.poll() is None:
                        player.command("set_property", "force-media-title", label_for(first))
            feeder(queue[1:])

        threading.Thread(target=start_queue, daemon=True).start()

        def monitor():
            sock = Mpv._connect(timeout=20)
            last = None
            while player.proc.poll() is None:
                pos = player.query(sock, "playlist-pos")
                if isinstance(pos, int) and pos != last and 0 <= pos < len(entries):
                    last = pos
                    track = entries[pos]
                    write_current(track)
                    log_play(track)
                time.sleep(0.4)

        threading.Thread(target=monitor, daemon=True).start()

        code = player.wait()
        return code or 0
    except SystemExit:
        return 0
    finally:
        if player is not None:
            player.terminate()
        release_single_instance()


if __name__ == "__main__":
    sys.exit(main())
