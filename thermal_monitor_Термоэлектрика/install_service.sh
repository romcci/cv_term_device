#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
TMP_FILE="$(mktemp)"
sed "s|@WORKDIR@|$ROOT_DIR|g" "$ROOT_DIR/systemd/thermal-monitor.service" | sudo tee "$TMP_FILE" >/dev/null
sudo mv "$TMP_FILE" /etc/systemd/system/thermal-monitor.service
sudo install -m 0755 "$ROOT_DIR/systemd/thermal-monitor-poweroff" /usr/local/bin/thermal-monitor-poweroff
sudo install -m 0440 "$ROOT_DIR/systemd/thermal-monitor-poweroff.sudoers" /etc/sudoers.d/thermal-monitor-poweroff
sudo visudo -cf /etc/sudoers.d/thermal-monitor-poweroff
sudo systemctl daemon-reload
sudo systemctl enable thermal-monitor.service
sudo systemctl restart thermal-monitor.service
echo "Service installed."
sudo systemctl status thermal-monitor.service --no-pager || true
