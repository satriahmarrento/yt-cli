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
import random
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ytm_preferences as prefs  # noqa: E402  (local module in ~/.config/ytfzf/lib)
import ytm_control  # noqa: E402

CONFIG_DIR = os.path.expanduser("~/.config/ytfzf")
LIB_DIR = os.path.dirname(os.path.abspath(__file__))
LOCK_PATH = os.path.join(CONFIG_DIR, "radio.lock")
IPC_PATH = os.path.join(CONFIG_DIR, "radio.sock")
CACHE_PATH = os.path.join(CONFIG_DIR, "url_cache.json")
VISITOR_PATH = os.path.join(CONFIG_DIR, "visitor.json")
CURRENT_PATH = os.path.join(CONFIG_DIR, "current.json")
KEYS_PATH = os.path.join(CONFIG_DIR, "radio-keys.conf")
CONTROL_PATH = os.path.join(CONFIG_DIR, "control.json")
FEEDBACK = os.path.join(LIB_DIR, "feedback.sh")

CACHE_TTL = 900
VISITOR_TTL = 30 * 60
CLIENT_VERSION = "1.20261117.06.00"
USER_AGENT = ("Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36")
FORMATS = ["251", "140", "250", "249", "234", "233", "139"]
PREFETCH_AHEAD = 3
MPV_AHEAD = 3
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
_VISITOR = {"value": None, "ts": 0.0}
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


def recent_track_ids(limit=120):
    """Return recent history IDs without loading the whole history file."""
    path = os.path.join(CONFIG_DIR, "history.jsonl")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            rows = deque(handle, maxlen=limit)
        return {json.loads(row).get("id") for row in rows if row.strip()}
    except Exception:
        return set()


def filter_banned(rows, banned, seen=()):
    """Never enqueue a banned track; de-duplicate the batch and session."""
    blocked = set(banned) | set(seen)
    result = []
    for row in rows:
        video_id = row.get("id")
        if video_id and video_id not in blocked:
            blocked.add(video_id)
            result.append(row)
    return result


def rank_recommendations(rows, preferences, recent=(), previous_artist=""):
    """Taste-weighted shuffle: liked artists rise, recent plays and repeats fall."""
    now = time.time()
    recent = set(recent)
    candidates = list(rows)
    fresh = [row for row in candidates if row["id"] not in recent]
    if fresh:
        candidates = fresh

    ordered = []
    while candidates:
        scores = []
        for row in candidates:
            value = prefs.score_track(row, preferences, now)
            artist = (row.get("artist") or "").strip().lower()
            if previous_artist and artist and artist == previous_artist.lower():
                value -= 45
            scores.append(value)
        floor = min(scores)
        weights = [max(1.0, score - floor + 1.0) for score in scores]
        index = random.choices(range(len(candidates)), weights=weights, k=1)[0]
        row = candidates.pop(index)
        ordered.append(row)
        previous_artist = row.get("artist") or previous_artist
    return ordered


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
        now = time.time()
        if (not force and _VISITOR["value"]
                and now - _VISITOR.get("ts", 0) < VISITOR_TTL):
            return _VISITOR["value"]
        saved = {}
        try:
            with open(VISITOR_PATH, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
        except Exception:
            saved = {}
        if not force:
            value = saved.get("value")
            if (value and now - saved.get("ts", 0) < VISITOR_TTL):
                _VISITOR["value"] = value
                _VISITOR["ts"] = saved.get("ts", now)
                return value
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
            previous = _VISITOR.get("value") or saved.get("value")
            _VISITOR["value"] = value
            _VISITOR["ts"] = now
            try:
                os.makedirs(CONFIG_DIR, exist_ok=True)
                tmp = VISITOR_PATH + ".tmp"
                with open(tmp, "w", encoding="utf-8") as handle:
                    json.dump({"value": value, "ts": now}, handle)
                os.replace(tmp, VISITOR_PATH)
            except Exception:
                pass
            if previous and previous != value:
                # URLs signed for an older visitor token can be rejected by
                # googlevideo with HTTP 403; drop cached URLs from that token.
                try:
                    os.unlink(CACHE_PATH)
                except OSError:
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


class RadioControl:
    """Adapter between the phone web remote and the active mpv playlist."""
    ACTIONS = ("toggle", "play", "pause", "next", "prev", "like", "dislike", "skip", "ban", "stop", "browser-audio")

    def __init__(self, player, entries, entries_lock):
        self.player = player
        self.entries = entries
        self.entries_lock = entries_lock

    def _pos(self):
        pos = self.player.query(self.player.sock, "playlist-pos")
        return pos if isinstance(pos, int) else None

    def current(self):
        pos = self._pos()
        if pos is None:
            return None
        with self.entries_lock:
            if 0 <= pos < len(self.entries):
                return dict(self.entries[pos])
        return None

    def state(self):
        track = self.current() or {}
        return {
            "id": track.get("id", ""),
            "title": track.get("title", "") or track.get("id", ""),
            "artist": track.get("artist", ""),
            "position": self.player.query(self.player.sock, "time-pos") or 0.0,
            "duration": self.player.query(self.player.sock, "duration") or 0.0,
            "paused": bool(self.player.query(self.player.sock, "pause")),
        }

    def action(self, name):
        if name not in self.ACTIONS:
            return {"ok": False, "message": "Aksi tidak dikenal"}
        if name == "toggle":
            self.player.command("cycle", "pause")
            return {"ok": True}
        if name in ("play", "pause"):
            self.player.command("set_property", "pause", name == "pause")
            return {"ok": True}
        if name == "browser-audio":
            # The browser plays the audible copy so Chrome shows media controls;
            # mpv stays as the queue/timeline engine without sound.
            self.player.command("set_property", "mute", True)
            return {"ok": True}
        if name == "next":
            self.player.command("playlist-next", "force")
            return {"ok": True}
        if name == "prev":
            self.player.command("playlist-prev", "force")
            return {"ok": True}
        if name == "stop":
            self.player.command("quit")
            return {"ok": True, "message": "ytra dihentikan"}
        track = self.current()
        if not track:
            return {"ok": False, "message": "Tidak ada lagu yang diputar"}
        prefs.log_event(name, track.get("id", ""), track.get("title", ""),
                        track.get("artist", ""))
        if name == "ban":
            self.player.command("playlist-next", "force")
            return {"ok": True, "message": "Diban — lanjut lagu berikutnya"}
        return {"ok": True, "message": {
            "like": "Disukai ❤",
            "dislike": "Tidak suka 👎",
            "skip": "Dilewati ⏭",
        }.get(name, name)}


def write_control_url(url):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        tmp = CONTROL_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"pid": os.getpid(), "url": url}, handle)
        os.replace(tmp, CONTROL_PATH)
    except Exception:
        pass


def clear_control_url():
    try:
        with open(CONTROL_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if data.get("pid") == os.getpid():
            os.unlink(CONTROL_PATH)
    except Exception:
        pass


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
    banned = set(prefs.load().get("banned", []))
    row = next((candidate for candidate in rows if candidate["id"] not in banned), None)
    if row is None:
        print("Tidak ada hasil untuk: " + query, file=sys.stderr)
        return None, None
    write_current({"id": row["id"], "title": row.get("title", ""),
                   "artist": row.get("artist", ""), "duration": ""})
    return row["id"], row


def main():
    args = sys.argv[1:]
    if not args:
        print("usage: ytm_radio.py SEED_ID [LIMIT] | --query QUERY", file=sys.stderr)
        return 2

    # Warm a fresh visitor token in parallel with the search so the first
    # player request can fire the moment the seed id is known.
    threading.Thread(target=get_visitor, kwargs={"force": True}, daemon=True).start()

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
    server = None

    def _shutdown(signum, frame):
        raise SystemExit(0)

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(sig, _shutdown)
        except Exception:
            pass

    acquire_single_instance()
    try:
        preferences = prefs.load()
        if seed_id in set(preferences.get("banned", [])):
            print("Seed ini ada di daftar ban; unban dulu untuk memutarnya.", file=sys.stderr)
            return 1

        # Start the slow queue fetch and the first URL lookup concurrently,
        # and bring mpv up while both are in flight.
        queue_box = {}

        def load_queue():
            try:
                queue_box["rows"] = fetch_queue(seed_id, limit)
            except Exception:
                queue_box["rows"] = []

        threading.Thread(target=load_queue, daemon=True).start()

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
        ready = []
        ready_condition = threading.Condition()
        entries_lock = threading.Lock()
        session_ids = {seed_id}
        session_history = deque([seed_id], maxlen=200)
        recent_ids = recent_track_ids()
        last_artist = first.get("artist", "")

        control = RadioControl(player, entries, entries_lock)
        try:
            port = int(os.environ.get("YTM_CONTROL_PORT", "8765"))
            server = ytm_control.start_server(control, port=port, resolver=resolve_track)
            control_url = f"http://127.0.0.1:{server.server_port}"
            write_control_url(control_url)
            print(f"📱 Kontrol HP: {control_url}", flush=True)
            if os.environ.get("YTR_NO_BROWSER") != "1" and shutil.which("am"):
                subprocess.Popen(
                    ["am", "start", "-a", "android.intent.action.VIEW", "-d", control_url],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as exc:
            print(f"⚠ Kontrol HP tidak aktif: {exc}", flush=True)

        def player_alive():
            return player.proc.poll() is None

        def prefetch():
            nonlocal last_artist, session_ids
            cursor = seed_id
            empty_batches = 0
            while player_alive():
                preferences = prefs.load()
                banned = set(preferences.get("banned", []))
                try:
                    candidates = fetch_queue(cursor, limit)
                except Exception:
                    candidates = []
                candidates = filter_banned(candidates, banned, session_ids)

                if not candidates:
                    empty_batches += 1
                    if empty_batches >= 2:
                        # Cycle from the original seed but retain a cooldown for
                        # recently played IDs; a YTM queue should never end a session.
                        cursor = seed_id
                        session_ids = set(list(session_history)[-30:])
                        empty_batches = 0
                    time.sleep(2)
                    continue

                empty_batches = 0
                ordered = rank_recommendations(
                    candidates, preferences, recent_ids, last_artist
                )
                queued = False
                for track in ordered:
                    if not player_alive():
                        return
                    while player_alive():
                        with ready_condition:
                            if len(ready) < PREFETCH_AHEAD:
                                break
                            ready_condition.wait(timeout=0.5)
                    if not player_alive():
                        return

                    # The ban list may have changed while yt-dlp was resolving.
                    if track["id"] in set(prefs.load().get("banned", [])):
                        continue
                    url = resolve_url(track["id"])
                    if not url:
                        continue
                    with ready_condition:
                        ready.append((track, url))
                        ready_condition.notify_all()
                    session_ids.add(track["id"])
                    session_history.append(track["id"])
                    last_artist = track.get("artist", "")
                    cursor = track["id"]
                    queued = True

                if not queued:
                    cursor = seed_id
                    time.sleep(1)

        def feeder():
            while player_alive():
                pos = player.query(player.sock, "playlist-pos")
                count = player.query(player.sock, "playlist-count")
                pending = count - pos - 1 if isinstance(count, int) and isinstance(pos, int) else 0
                if pending >= MPV_AHEAD:
                    time.sleep(0.3)
                    continue

                with ready_condition:
                    if not ready:
                        ready_condition.wait(timeout=0.5)
                        continue
                    item = ready.pop(0)
                    ready_condition.notify_all()
                track, url = item
                if track["id"] in set(prefs.load().get("banned", [])):
                    continue
                if player.append(url, label_for(track)):
                    with entries_lock:
                        entries.append(track)

        threading.Thread(target=prefetch, daemon=True).start()
        threading.Thread(target=feeder, daemon=True).start()

        def monitor():
            sock = Mpv._connect(timeout=20)
            last = None
            while player_alive():
                pos = player.query(sock, "playlist-pos")
                with entries_lock:
                    entry_count = len(entries)
                if isinstance(pos, int) and pos != last and 0 <= pos < entry_count:
                    last = pos
                    with entries_lock:
                        track = entries[pos]
                    write_current(track)
                    log_play(track)

                # If a song is banned during playback, remove it from mpv's
                # already-appended upcoming queue as well as future batches.
                banned = set(prefs.load().get("banned", []))
                if isinstance(pos, int):
                    with entries_lock:
                        remove = [i for i in range(len(entries) - 1, pos, -1)
                                  if entries[i].get("id") in banned]
                        for index in remove:
                            player.command("playlist-remove", index)
                            entries.pop(index)
                time.sleep(0.4)

        threading.Thread(target=monitor, daemon=True).start()

        code = player.wait()
        return code or 0
    except SystemExit:
        return 0
    finally:
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        clear_control_url()
        if player is not None:
            player.terminate()
        release_single_instance()


if __name__ == "__main__":
    sys.exit(main())
