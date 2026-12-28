# Handoff — yt-cli

_Last updated: 2026-12-28_

## Current state

- Branch: `main` (tracks `origin/main`)
- Repo: `/data/data/com.termux/files/home/yt-cli`
- Environment: Android / Termux
- Latest code commit before this handoff: `74250fe fix: play real audio in browser so Chrome media controls appear`
- Working tree was clean before adding this file.

## What this project is

A terminal YouTube Music / YouTube player built on `ytfzf` + `mpv`, with:

- `yt` — search/play YouTube Music (standard mode, supports multi-select queue)
- `ytr` — YouTube Music radio via the `ytfzf` radio URL handler
- `ytra` — exact-first instant radio (`lib/ytm_radio.py --query "<song>"`)
- `yty`, `ytyr`, `ytya` — same commands using regular YouTube
- Feedback commands: `ytm-like`, `ytm-dislike`, `ytm-skip`, `ytm-ban`, `ytm-show`, `ytm-reset`
- Phone web remote: `ytm-control` (also auto-opens from `ytra`)

## Architecture / files

| Path | Purpose |
| --- | --- |
| `lib/ytm_radio.py` | Core radio engine: search seed, queue fetch, recommendation ranking, prefetch, mpv IPC, controls, browser remote integration |
| `lib/ytm_preferences.py` | Local taste engine: like/dislike/ban/play history, artist scoring, seed picking |
| `lib/ytm_control.py` | Loopback HTTP server + phone UI (`http://127.0.0.1:8765`), cover art, `/state`, `/action/*`, browser audio stream |
| `lib/feedback.sh` | mpv key bindings (`y` like, `x` dislike, `b` ban) |
| `bin/yt` | Main ytfzf wrapper (~3.8k lines, vendored/customized) |
| `bin/ytra` | Launches `ytm_radio.py --query "$*"` |
| `bin/ytr` | `yt -m -u radio` |
| `bin/ytm-*` | Preference / control helpers installed to `~/.local/bin` or `$PREFIX/bin` |
| `config/ytfzf/conf.sh` | ytfzf config, default `scrape="ytmusic"`, audio format prefs |
| `config/ytfzf/url-handlers/radio` | Radio handler: single audio pick uses `ytm_radio.py`; otherwise mpv yt-dlp playlist |
| `config/ytfzf/scrapers/ytmusic` | YouTube Music scraper |
| `config/mpv/mpv.conf` | mpv defaults (volume 75, cache/readahead, reconnect) |
| `tests/` | Unit tests: `test_radio_policy.py`, `test_control.py` |

## Key behavior and decisions

- **Exact-first `ytra`:** song/title queries play the first non-banned YTM match first, then continue with shuffled recommendations. Mood/genre queries (`lofi`, `chill`, `rock`, etc.) use the smart weighted seed picker instead.
- **Continuous radio:** `prefetch()` fetches batches from the current track, filters banned/seen IDs, ranks with `rank_recommendations()`, resolves URLs ahead, and keeps the session going. `feeder()` appends to mpv using IPC.
- **Ban handling:** banned tracks are filtered from future batches, checked again before queueing, and removed from mpv's already queued items while playing.
- **Fast audio resolution:** `lib/ytm_radio.py` uses the InnerTube `VISIONOS` player API first (with anonymous `visitorData`), falling back to `yt-dlp` on 403/errors. It prefetches ahead and caches URLs.
- **Visitor token / 403 fix:** `visitorData` is cached for 30 minutes (`VISITOR_TTL`), a fresh token is fetched on each `ytra` launch, and stale URL cache entries are dropped when the visitor token rotates. Root cause of old HTTP 403 playback errors was a stale visitor token producing rejected `googlevideo` URLs.
- **Phone remote + Chrome media controls:** `ytra` starts a loopback control server and auto-opens the page. The user taps **Putar di browser** once; the browser plays real audio while mpv is muted as the queue engine, enabling native Chrome media notification/lock-screen controls. `YTR_NO_BROWSER=1` disables auto-open; `ytm-control` reopens the remote.
- **Single player:** lock/IPC files in `~/.config/ytfzf/` prevent concurrent sessions and kill stale mpv processes.

## Runtime state / config paths

- `~/.config/ytfzf/preferences.json` — likes/dislikes/bans/artist scores/seed uses
- `~/.config/ytfzf/history.jsonl` — play/feedback history
- `~/.config/ytfzf/current.json` — current track metadata
- `~/.config/ytfzf/url_cache.json` — prefetched stream URL cache (TTL 900s)
- `~/.config/ytfzf/visitor.json` — cached InnerTube visitor token (TTL 30m)
- `~/.config/ytfzf/radio.sock`, `radio.lock` — mpv IPC / single-instance lock
- `~/.config/ytfzf/control.json` — phone remote URL
- `~/.config/ytfzf/lib/` — installed copies of `lib/*` (synced by `install.sh`)
- `~/.config/ytfzf/conf.sh`, `url-handlers/`, `scrapers/` — ytfzf config
- `~/.config/mpv/mpv.conf`, `input.conf`

## Install / update

```bash
bash install.sh
```

On Termux it installs deps via `pkg` and copies binaries into `$PREFIX/bin`, configs into `~/.config/ytfzf` and `~/.config/mpv`. On Linux/macOS it uses the detected package manager and falls back to `uv`/`pipx`/`pip` for `yt-dlp`.

## Verification

```bash
python3 -m py_compile lib/ytm_radio.py lib/ytm_preferences.py lib/ytm_control.py
python3 -m unittest discover -s tests
```

Tests cover banned/duplicate filtering, taste-weighted ranking, seed picking (banned + metadata persistence), control server endpoints, transport actions, browser-audio muting, and like/ban feedback.

## Recent notable commits

- `74250fe` fix: play real audio in browser so Chrome media controls appear
- `f57a5f8` feat: redesign ytra phone controller and add media session controls
- `ff2cff7` fix: auto-open ytra phone remote and validate control server
- `df24296` feat: phone web remote for ytra playback controls
- `e6428b4` feat: continuous smart radio with ban filtering and fresh InnerTube tokens
- `a234b73` fix(install): install missing dependencies on Linux/macOS with yt-dlp fallback
- `83ceb72` chore: raise default volume to 75%
- `7733c03` perf: resolve audio via InnerTube and overlap startup for instant playback

## Known caveats / possible follow-ups

- Browser audio requires one user tap (browser autoplay policy); until tapped, mpv audio is used.
- Phone remote binds loopback only (`127.0.0.1`) and is intended for local/phone browser access on the same device; `ytm-control` Android auto-open uses `am start`.
- InnerTube URLs can still be rejected mid-session if YouTube rotates experiments; rerunning `ytra` refreshes the visitor token.
- Keep `reconnect_streamed` out of `mpv.conf` for HLS — it causes reconnect loops/buffering (documented in config comments).
- `ytm_radio.py` prefers direct InnerTube audio; `config/ytfzf/conf.sh` still keeps HLS-first prefs for the ytfzf mpv playlist fallback path.
