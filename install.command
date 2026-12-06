#!/bin/bash
# QuietCut interactive installer for macOS (double-click in Finder or run in Terminal).
cd "$(dirname "$0")" || exit 1
ROOT="$(pwd)"
CCX="panel/io.github.tecnotutostv.quietcut_premierepro.ccx"
UPIA="/Library/Application Support/Adobe/Adobe Desktop Common/RemoteComponents/UPI/UnifiedPluginInstallerAgent/UnifiedPluginInstallerAgent.app/Contents/MacOS/UnifiedPluginInstallerAgent"
LABEL="io.github.tecnotutostv.quietcut.engine"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

pause_end() { read -r -p "Press Enter to close..."; }

echo "============================================================"
echo "  QuietCut Installer (Premiere Pro Local Silence Cutter)"
echo "============================================================"
echo

if [ ! -x .venv/bin/python ]; then
  echo "[1/4] Creating Python virtual environment (.venv)..."
  if ! python3 -m venv .venv; then
    echo "ERROR: Could not create virtual environment. Install Python 3.10+ from https://www.python.org/downloads/."
    pause_end
    exit 1
  fi
fi

echo
echo "[2/4] Optional Local Whisper (100% offline, no cloud APIs)"
echo "  - Enables 'Protect words' (never cuts inside quiet words) and 'Auto threshold'."
echo "  - Uses Apple Silicon GPU (mlx-whisper) on M1/M2/M3/M4 Macs."
echo "  - Downloads ~1.6 GB model on first use into models/."
echo "  - Choose N for a fast, lightweight FFmpeg-only install."
echo
read -r -p "Install local Whisper? [y/N]: " WANT_W
WHISPER_FLAG="--no-whisper"
case "$WANT_W" in
  [yYsS]|[yY][eE][sS]|[sS][iI]) WHISPER_FLAG="--whisper" ;;
esac

if ! .venv/bin/python engine/install_deps.py "$WHISPER_FLAG"; then
  pause_end
  exit 1
fi

echo
echo "[3/4] Packaging and installing QuietCut panel for Premiere Pro..."
rm -f "$CCX"
(cd panel && zip -q -X "../$CCX" manifest.json index.html index.js) || {
  echo "ERROR: Failed to build $CCX"
  pause_end
  exit 1
}
if [ -x "$UPIA" ]; then
  for _ in 1 2 3 4; do
    "$UPIA" --list all 2>/dev/null | grep -q "QuietCut" || break
    "$UPIA" --remove "QuietCut" >/dev/null 2>&1
  done
  "$UPIA" --install "$ROOT/$CCX"
else
  echo "Opening $CCX so Adobe Creative Cloud can install it..."
  open "$CCX"
fi

echo
echo "[4/4] Background Engine Autostart"
read -r -p "Start QuietCut Engine automatically in background on macOS login? [Y/n]: " WANT_AUTO
case "$WANT_AUTO" in
  [nN]|[nN][oO])
    echo "  Autostart skipped. Run ./start-engine.command whenever you want to use QuietCut."
    ;;
  *)
    case "$ROOT" in
      "$HOME/Documents"*|"$HOME/Desktop"*|"$HOME/Downloads"*)
        echo "  NOTE: Project is inside $ROOT."
        echo "  macOS restricts background LaunchAgents in Documents/Desktop/Downloads."
        echo "  If autostart cannot start the engine, move QuietCut to e.g. $HOME/QuietCut and re-run install.command."
        ;;
    esac
    mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs" cache
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$ROOT/.venv/bin/python</string>
    <string>$ROOT/engine/server.py</string>
    <string>--log</string>
    <string>$ROOT/cache/engine.log</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/QuietCut-engine.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/QuietCut-engine.log</string>
</dict>
</plist>
EOF
    launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null
    launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null || launchctl load -w "$PLIST"
    echo "  Autostart enabled and QuietCut Engine is now running in the background."
    echo "  (To disable later: run ./uninstall-autostart.command)"
    ;;
esac

echo
echo "============================================================"
echo "  Done! Restart Premiere Pro, then open:"
echo "  Window -> Extensions (UXP) -> QuietCut"
echo "============================================================"
pause_end
