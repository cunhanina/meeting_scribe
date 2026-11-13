#!/usr/bin/env bash
set -euo pipefail

# Builds a double-clickable macOS .app bundle at dist/Meeting Scribe.app
# using the project's .venv and assets/icon.icns.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="Meeting Scribe"
APP_BUNDLE="$ROOT_DIR/dist/$APP_NAME.app"
VENV_PYTHON="$ROOT_DIR/.venv/bin/python"

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "Error: macOS .app bundling is only supported on macOS."
    exit 1
fi

if [[ ! -x "$VENV_PYTHON" ]]; then
    echo "Virtual environment not found. Running uv sync first..."
    (cd "$ROOT_DIR" && uv sync)
fi

rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"

if [[ -f "$ROOT_DIR/assets/icon.icns" ]]; then
    cp "$ROOT_DIR/assets/icon.icns" "$APP_BUNDLE/Contents/Resources/icon.icns"
fi

cat <<EOF > "$APP_BUNDLE/Contents/MacOS/meeting_scribe"
#!/usr/bin/env bash
cd "$ROOT_DIR"
exec "$VENV_PYTHON" "$ROOT_DIR/main.py"
EOF
chmod +x "$APP_BUNDLE/Contents/MacOS/meeting_scribe"

cat <<'EOF' > "$APP_BUNDLE/Contents/Info.plist"
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>meeting_scribe</string>
    <key>CFBundleIconFile</key>
    <string>icon</string>
    <key>CFBundleIdentifier</key>
    <string>com.ninacunha.meetingscribe</string>
    <key>CFBundleName</key>
    <string>Meeting Scribe</string>
    <key>CFBundleDisplayName</key>
    <string>Meeting Scribe</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>0.2.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSMicrophoneUsageDescription</key>
    <string>Meeting Scribe needs microphone access to record voice and meetings.</string>
    <key>NSScreenCaptureUsageDescription</key>
    <string>Meeting Scribe needs Screen &amp; System Audio Recording permission to capture pure computer audio without microphone bleed.</string>
</dict>
</plist>
EOF

codesign --force --deep --sign - "$APP_BUNDLE"
echo "Built: $APP_BUNDLE"
echo "You can drag 'dist/Meeting Scribe.app' into /Applications or open it via Spotlight."
