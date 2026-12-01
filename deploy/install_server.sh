#!/bin/bash
# Ubuntu/Debian serverga o'rnatish yoki yangilash (root sifatida, repo ichidan):
#   sudo bash deploy/install_server.sh
# Bot /opt/ovozbot ga, alohida "ovozbot" foydalanuvchisi nomidan, faqat TTS rejimida o'rnatiladi.
set -euo pipefail

BASE=/opt/ovozbot
SRC="$(cd "$(dirname "$0")/.." && pwd)"

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ffmpeg python3-venv git >/dev/null

id ovozbot >/dev/null 2>&1 || useradd --system --home-dir "$BASE" --shell /usr/sbin/nologin ovozbot
mkdir -p "$BASE/app/data" "$BASE/.cache"

if [[ "$SRC" != "$BASE/app" ]]; then
  rsync -a --delete --exclude data --exclude .env --exclude venv --exclude .git "$SRC/" "$BASE/app/"
fi

[[ -x "$BASE/venv/bin/python" ]] || python3 -m venv "$BASE/venv"
# Faqat TTS uchun kerakli paketlar (torch/transformers o'rnatilmaydi)
"$BASE/venv/bin/pip" install -q --upgrade pip
"$BASE/venv/bin/pip" install -q "python-telegram-bot==22.8" "python-dotenv>=1.0" "gapiring==0.2.0"

if [[ ! -f "$BASE/app/.env" ]]; then
  cp "$BASE/app/.env.example" "$BASE/app/.env"
  echo "⚠️  $BASE/app/.env yaratildi — BOT_TOKEN ni yozing va qayta ishga tushiring."
fi
chown -R ovozbot:ovozbot "$BASE"
chmod 600 "$BASE/app/.env"

cp "$BASE/app/deploy/ovozbot.service" /etc/systemd/system/ovozbot.service
systemctl daemon-reload
systemctl enable ovozbot >/dev/null 2>&1
systemctl restart ovozbot
sleep 3
systemctl --no-pager --lines=5 status ovozbot
