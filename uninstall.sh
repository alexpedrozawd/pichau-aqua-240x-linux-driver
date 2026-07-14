#!/usr/bin/env bash
# pichau-aqua-240x-linux-driver -- uninstaller
# Removes the systemd service, installed driver files, and the udev rule.
# Does NOT remove pyserial/python3 (those are general-purpose, not ours to
# take away) and does NOT remove you from the 'dialout' group (harmless to
# keep, and other serial devices may rely on it).

set -uo pipefail

INSTALL_DIR="$HOME/.local/share/pichau-aqua240x"
SERVICE_NAME="pichau-display.service"
UDEV_RULE_PATH="/etc/udev/rules.d/61-pichau-aqua240x-tempdisp.rules"

log()  { printf '\033[1;32m[+]\033[0m %s\n' "$1"; }

if systemctl --user is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
  log "Stopping $SERVICE_NAME..."
  systemctl --user stop "$SERVICE_NAME"
fi
if systemctl --user is-enabled --quiet "$SERVICE_NAME" 2>/dev/null; then
  log "Disabling $SERVICE_NAME..."
  systemctl --user disable "$SERVICE_NAME"
fi

if [ -f "$HOME/.config/systemd/user/$SERVICE_NAME" ]; then
  log "Removing service unit file..."
  rm -f "$HOME/.config/systemd/user/$SERVICE_NAME"
  systemctl --user daemon-reload
fi

if [ -d "$INSTALL_DIR" ]; then
  log "Removing $INSTALL_DIR..."
  rm -rf "$INSTALL_DIR"
fi

if [ -f "$UDEV_RULE_PATH" ]; then
  log "Removing udev rule (needs sudo)..."
  sudo rm -f "$UDEV_RULE_PATH"
  sudo udevadm control --reload-rules
fi

log "Uninstall complete. The pump display will keep showing whatever it last"
log "received until you unplug and replug the cable (it goes blank on"
log "disconnect, same as when the driver stops)."
