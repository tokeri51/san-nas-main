#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/opt/san-nas"
APP_USER="gatestor"
PY_BIN="/usr/bin/python3.9"

sudo mkdir -p "$APP_DIR"
sudo chown -R "$APP_USER:$APP_USER" "$APP_DIR"

# Create venv and install deps
sudo -u "$APP_USER" bash -c "
  cd $APP_DIR
  test -d .venv || $PY_BIN -m venv .venv
  source .venv/bin/activate
  pip install --upgrade pip
  pip install -r requirements.txt
"

# Install systemd unit to /etc (copy from repo contrib folder)
sudo install -D -m 0644 contrib/systemd/san-nas.service /etc/systemd/system/san-nas.service

sudo systemctl daemon-reload
sudo systemctl enable san-nas
echo 'Install complete. Start with: sudo systemctl start san-nas'
