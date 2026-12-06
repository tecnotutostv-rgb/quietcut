#!/bin/bash
# Removes QuietCut Engine LaunchAgent autostart on macOS and stops any running background instance.
LABEL="io.github.tecnotutostv.quietcut.engine"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null
launchctl unload -w "$PLIST" 2>/dev/null
rm -f "$PLIST"
pkill -f "quietcut.*server.py" 2>/dev/null
echo "QuietCut background autostart removed and engine stopped."
read -r -p "Press Enter to close..."
