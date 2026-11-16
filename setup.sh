#!/usr/bin/env bash
set -euo pipefail

echo "=========================================="
echo "   Meeting Scribe — Quick Setup"
echo "=========================================="

# 1. Ensure uv is available
if ! command -v uv >/dev/null 2>&1; then
    if command -v brew >/dev/null 2>&1; then
        echo "[1/4] Installing uv via Homebrew..."
        brew install uv
    else
        echo "[1/4] Installing uv..."
        curl -LsSf https://astral.sh/uv/install.sh | sh
        export PATH="$HOME/.local/bin:$PATH"
    fi
else
    echo "[1/4] uv detected."
fi

# 2. Sync Python dependencies
echo "[2/4] Syncing Python environment..."
uv sync

# 3. macOS native audio tap + JetBrains Mono + .app bundle
if [[ "$(uname -s)" == "Darwin" ]]; then
    if command -v brew >/dev/null 2>&1; then
        if ! ls ~/Library/Fonts/*JetBrainsMono* /Library/Fonts/*JetBrainsMono* >/dev/null 2>&1; then
            echo "[3/4] Installing JetBrains Mono font (optional, for crisp transcripts)..."
            brew install --cask font-jetbrains-mono >/dev/null 2>&1 || true
        fi
    fi

    if command -v swiftc >/dev/null 2>&1; then
        echo "[3/4] Building native macOS ScreenCaptureKit audio tap..."
        APP_DIR="audio/bin/MeetingScribeAudioTap.app"
        mkdir -p "$APP_DIR/Contents/MacOS" /tmp/meeting_scribe_swift_cache
        swiftc -O -parse-as-library \
            -module-cache-path /tmp/meeting_scribe_swift_cache \
            audio/macos_audio_tap.swift \
            -o "$APP_DIR/Contents/MacOS/macos_audio_tap" \
            -framework ScreenCaptureKit \
            -framework CoreMedia \
            -framework AVFoundation \
            -framework Foundation
        cat <<'EOF' > "$APP_DIR/Contents/Info.plist"
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>macos_audio_tap</string>
    <key>CFBundleIdentifier</key>
    <string>com.ninacunha.meetingscribe.audiotap</string>
    <key>CFBundleName</key>
    <string>MeetingScribeAudioTap</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
    <key>LSUIElement</key>
    <true/>
</dict>
</plist>
EOF
        codesign --force --deep --sign - "$APP_DIR"
        echo "      Native macOS system audio capture ready (no BlackHole required)."
    else
        echo "[3/4] Warning: swiftc not found. Install Xcode Command Line Tools (xcode-select --install) or BlackHole 2ch."
    fi

    echo "[3/4] Building double-clickable dist/Meeting Scribe.app..."
    bash scripts/build_macos_app.sh
else
    echo "[3/4] Non-macOS system detected — using sounddevice loopback devices."
fi

# 4. Check Ollama
if command -v ollama >/dev/null 2>&1; then
    echo "[4/4] Ollama detected."
    if ! curl -sf http://localhost:11434/api/tags >/dev/null 2>&1; then
        echo "      Tip: Start Ollama in the background with: ollama serve"
    fi
else
    echo "[4/4] Warning: Ollama not found. Install from https://ollama.com/ and run: ollama pull llama3.2"
fi

echo ""
echo "Setup complete!"
if [[ "$(uname -s)" == "Darwin" ]]; then
    echo "  • Launch app:      open \"dist/Meeting Scribe.app\""
fi
echo "  • Or via terminal: uv run main.py"
echo "  • Run tests:       uv run pytest"
