#!/usr/bin/env bash
set -e

echo "🎵 Installing YT CLI & Radio Mode..."

# 1. Detect Termux vs Standard Linux/macOS
if [ -n "$PREFIX" ] && [ -d "$PREFIX" ]; then
    echo "🤖 Termux environment detected."
    pkg update -y
    pkg install -y fzf jq curl yt-dlp mpv
    BIN_DIR="$PREFIX/bin"
    CONFIG_BASE="$HOME/.config"
else
    BIN_DIR="$HOME/.local/bin"
    CONFIG_BASE="$HOME/.config"
    mkdir -p "$BIN_DIR"

    # Install missing runtime dependencies on Linux/macOS too (previously only Termux did this)
    missing=""
    for cmd in python3 fzf jq curl yt-dlp mpv; do
        command -v "$cmd" >/dev/null 2>&1 || missing="$missing $cmd"
    done
    if [ -n "$missing" ]; then
        echo "📦 Missing dependencies:$missing"
        pkgs=""
        for cmd in $missing; do
            if [ "$cmd" = "python3" ] && { command -v pacman >/dev/null 2>&1 || command -v brew >/dev/null 2>&1; }; then
                pkgs="$pkgs python"
            else
                pkgs="$pkgs $cmd"
            fi
        done
        SUDO=""
        if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then SUDO="sudo"; fi
        if command -v pacman >/dev/null 2>&1; then
            $SUDO pacman -S --needed --noconfirm $pkgs || echo "⚠️ pacman install failed, continuing..."
        elif command -v apt-get >/dev/null 2>&1; then
            { $SUDO apt-get update -y && $SUDO apt-get install -y $pkgs; } || echo "⚠️ apt install failed, continuing..."
        elif command -v dnf >/dev/null 2>&1; then
            $SUDO dnf install -y $pkgs || echo "⚠️ dnf install failed, continuing..."
        elif command -v zypper >/dev/null 2>&1; then
            $SUDO zypper --non-interactive install $pkgs || echo "⚠️ zypper install failed, continuing..."
        elif command -v brew >/dev/null 2>&1; then
            brew install $pkgs || echo "⚠️ brew install failed, continuing..."
        else
            echo "⚠️ Unknown package manager; install manually:$missing"
        fi
    fi
    # Fallback when the distro repo has no yt-dlp package
    if ! command -v yt-dlp >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/yt-dlp" ]; then
        echo "📥 Installing yt-dlp..."
        if command -v uv >/dev/null 2>&1; then
            uv tool install yt-dlp || true
        elif command -v pipx >/dev/null 2>&1; then
            pipx install yt-dlp || true
        elif command -v python3 >/dev/null 2>&1; then
            python3 -m pip install --user --break-system-packages yt-dlp || python3 -m pip install --user yt-dlp || true
        fi
    fi
    if ! command -v yt-dlp >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/yt-dlp" ]; then
        echo "⚠️ yt-dlp is still missing; stream fallback will not work until you install it."
    fi
fi

# 2. Copy binaries + preference engine
mkdir -p "$CONFIG_BASE/ytfzf/lib"
cp lib/ytm_preferences.py lib/ytm_radio.py lib/ytm_control.py lib/feedback.sh "$CONFIG_BASE/ytfzf/lib/"
chmod +x "$CONFIG_BASE/ytfzf/lib/ytm_preferences.py" "$CONFIG_BASE/ytfzf/lib/ytm_radio.py" "$CONFIG_BASE/ytfzf/lib/ytm_control.py" "$CONFIG_BASE/ytfzf/lib/feedback.sh"
cp bin/yt "$BIN_DIR/yt"
cp bin/ytr "$BIN_DIR/ytr"
cp bin/ytra "$BIN_DIR/ytra"
cp bin/yty "$BIN_DIR/yty"
cp bin/ytyr "$BIN_DIR/ytyr"
cp bin/ytya "$BIN_DIR/ytya"
cp bin/ytra-smart "$BIN_DIR/ytra-smart"
cp bin/ytm-like bin/ytm-dislike bin/ytm-skip bin/ytm-ban bin/ytm-reset bin/ytm-show bin/ytm-control "$BIN_DIR/"
chmod +x "$BIN_DIR/yt" "$BIN_DIR/ytr" "$BIN_DIR/ytra" \
  "$BIN_DIR/yty" "$BIN_DIR/ytyr" "$BIN_DIR/ytya" \
  "$BIN_DIR/ytra-smart" "$BIN_DIR/ytm-like" "$BIN_DIR/ytm-dislike" "$BIN_DIR/ytm-skip" "$BIN_DIR/ytm-ban" "$BIN_DIR/ytm-reset" "$BIN_DIR/ytm-show" "$BIN_DIR/ytm-control"

# 3. Setup ytfzf configurations
mkdir -p "$CONFIG_BASE/ytfzf/url-handlers" "$CONFIG_BASE/ytfzf/scrapers"
cp config/ytfzf/conf.sh "$CONFIG_BASE/ytfzf/conf.sh"
cp config/ytfzf/url-handlers/radio "$CONFIG_BASE/ytfzf/url-handlers/radio"
cp config/ytfzf/scrapers/ytmusic "$CONFIG_BASE/ytfzf/scrapers/ytmusic"
chmod +x "$CONFIG_BASE/ytfzf/url-handlers/radio" "$CONFIG_BASE/ytfzf/scrapers/ytmusic"

# 4. Setup mpv configurations
mkdir -p "$CONFIG_BASE/mpv"
[ ! -f "$CONFIG_BASE/mpv/input.conf" ] && cp config/mpv/input.conf "$CONFIG_BASE/mpv/input.conf" || cp config/mpv/input.conf "$CONFIG_BASE/mpv/input.conf"
[ ! -f "$CONFIG_BASE/mpv/mpv.conf" ] && cp config/mpv/mpv.conf "$CONFIG_BASE/mpv/mpv.conf" || cp config/mpv/mpv.conf "$CONFIG_BASE/mpv/mpv.conf"

echo ""
echo "✅ YT CLI installed successfully!"
echo "🚀 Standard Search: yt -m \"nama lagu\""
echo "📻 Radio Autoplay:  ytr \"nama lagu\""
echo "⚡ Instant Autoplay: ytra \"nama lagu\""
