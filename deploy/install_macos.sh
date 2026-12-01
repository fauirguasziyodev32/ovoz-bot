#!/bin/bash
# Botni macOS'da fon xizmati qiladi: Mac yonganda o'zi ishga tushadi, yiqilsa qayta turadi.
#   bash deploy/install_macos.sh          — o'rnatish
#   bash deploy/install_macos.sh remove   — o'chirish
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="uz.ovozbot"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY="$DIR/venv/bin/python"

if [[ "${1:-}" == "remove" ]]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "O'chirildi."
  exit 0
fi

[[ -x "$PY" ]] || { echo "venv topilmadi: $PY  (avval README'dagi o'rnatish qadamlarini bajaring)"; exit 1; }
[[ -f "$DIR/.env" ]] || { echo ".env topilmadi (cp .env.example .env)"; exit 1; }
mkdir -p "$DIR/data" "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>$PY</string><string>$DIR/main.py</string></array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>StandardOutPath</key><string>$DIR/data/service.out.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/service.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "✅ Bot fon xizmati sifatida ishga tushdi."
echo "Loglar:    tail -f \"$DIR/data/bot.log\""
echo "To'xtatish: bash deploy/install_macos.sh remove"
