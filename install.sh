#!/usr/bin/env bash
# pichau-aqua-240x-linux-driver -- universal installer
#
# Designed to work on any systemd-based Linux distribution (Debian/Ubuntu/
# Mint/Pop!_OS, Fedora/RHEL/CentOS Stream, Arch/Manjaro/EndeavourOS,
# openSUSE, Alpine-with-systemd) from roughly 2020 onward. It detects your
# package manager, installs missing prerequisites, then installs the driver
# as a per-user background service that starts automatically on boot.
#
# What it does, in order:
#   1. Detect package manager and install: python3, python3-pip (if needed),
#      and optionally pyserial (driver has built-in zero-dependency fallback).
#   2. Install a udev rule so the device is accessible without root, both in
#      the current session (immediate ACL) and after future reboots/power outages
#      (0666 mode + group membership + udev tag).
#   3. Install the driver script and a systemd --user service that starts it
#      automatically, restarts it if it crashes, and survives reboots and
#      power outages (via `loginctl enable-linger`, so it runs even before
#      you log in).
#
# Safe to re-run: every step is idempotent.

set -euo pipefail
shopt -s nullglob  # so `for dev in /dev/ttyACM* /dev/hidraw*` expands to nothing
                    # (instead of the literal, non-existent pattern string) when
                    # no matching device files exist yet

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="$HOME/.local/share/pichau-aqua240x"
SERVICE_NAME="pichau-display.service"
UDEV_RULE_PATH="/etc/udev/rules.d/61-pichau-aqua240x-tempdisp.rules"
VID="1a86"
PID="484a"

log()  { printf '\033[1;32m[+]\033[0m %s\n' "$1"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$1"; }
err()  { printf '\033[1;31m[x]\033[0m %s\n' "$1" >&2; }

if [ "$(id -u)" -eq 0 ]; then
  err "Don't run this as root/sudo directly. Run it as your normal user;"
  err "it will ask for your sudo password only for the specific steps that need it."
  exit 1
fi

if ! command -v systemctl >/dev/null 2>&1; then
  err "systemd not found. This installer only supports systemd-based distros"
  err "(covers Ubuntu, Debian, Fedora, Arch, Mint, openSUSE, and most others)."
  exit 1
fi

# ---------------------------------------------------------------------------
# 1. Detect package manager and install prerequisites
# ---------------------------------------------------------------------------

PKG_MANAGER=""
for pm in apt-get dnf yum pacman zypper apk; do
  if command -v "$pm" >/dev/null 2>&1; then
    PKG_MANAGER="$pm"
    break
  fi
done

if [ -z "$PKG_MANAGER" ]; then
  warn "Could not detect a known package manager (apt/dnf/yum/pacman/zypper/apk)."
  warn "Make sure python3 and pyserial are installed manually, then re-run this script."
else
  log "Detected package manager: $PKG_MANAGER"
fi

install_pkgs() {
  case "$PKG_MANAGER" in
    apt-get) sudo apt-get update -qq && sudo apt-get install -y "$@" ;;
    dnf)     sudo dnf install -y "$@" ;;
    yum)     sudo yum install -y "$@" ;;
    pacman)  sudo pacman -Sy --needed --noconfirm "$@" ;;
    zypper)  sudo zypper --non-interactive install "$@" ;;
    apk)     sudo apk add --no-cache "$@" ;;
    *) warn "No known package manager, can't install: $*"; return 1 ;;
  esac
}

if ! command -v python3 >/dev/null 2>&1; then
  log "Installing python3..."
  case "$PKG_MANAGER" in
    apt-get) install_pkgs python3 python3-pip ;;
    dnf|yum) install_pkgs python3 python3-pip ;;
    pacman)  install_pkgs python python-pip ;;
    zypper)  install_pkgs python3 python3-pip ;;
    apk)     install_pkgs python3 py3-pip ;;
    *) err "No package manager available to install python3. Install it manually."; exit 1 ;;
  esac
  if ! command -v python3 >/dev/null 2>&1; then
    err "python3 still not found after attempting to install it. Please install"
    err "it manually for your distro and re-run this script."
    exit 1
  fi
else
  log "python3 already installed ($(python3 --version))."
fi

if ! python3 -c "import serial" >/dev/null 2>&1; then
  log "Installing pyserial..."
  installed=0
  case "$PKG_MANAGER" in
    apt-get) install_pkgs python3-serial && installed=1 ;;
    dnf|yum) install_pkgs python3-pyserial && installed=1 ;;
    pacman)  install_pkgs python-pyserial && installed=1 ;;
    zypper)  install_pkgs python3-pyserial && installed=1 ;;
    apk)     install_pkgs py3-pyserial && installed=1 ;;
  esac
  if [ "$installed" -ne 1 ] || ! python3 -c "import serial" >/dev/null 2>&1; then
    warn "Native package for pyserial not available/failed, falling back to pip3 --user."
    python3 -m pip install --user --break-system-packages pyserial 2>/dev/null \
      || python3 -m pip install --user pyserial
  fi
else
  log "pyserial already installed."
fi

if ! python3 -c "import serial" >/dev/null 2>&1; then
  log "pyserial not available; the driver will use its built-in zero-dependency standard library engine."
fi

# ---------------------------------------------------------------------------
# 2. udev rule: accessible without root, now and after reboot
# ---------------------------------------------------------------------------

log "Installing udev rule (needs sudo)..."
sudo tee "$UDEV_RULE_PATH" > /dev/null <<EOF
# Pichau Aqua 240X pump display (QinHeng/WCH "Temp-DISP" chip, ${VID}:${PID})
# Installed by pichau-aqua-240x-linux-driver's install.sh
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="${VID}", ATTRS{idProduct}=="${PID}", TAG+="uaccess", MODE="0666"
SUBSYSTEM=="tty", ATTRS{idVendor}=="${VID}", ATTRS{idProduct}=="${PID}", TAG+="uaccess", GROUP="dialout", MODE="0666"
EOF

sudo udevadm control --reload-rules
sudo udevadm trigger --action=add --subsystem-match=tty --subsystem-match=hidraw

log "Adding $USER to the 'dialout' group (needed for the service to access the"
log "device after a reboot with no one logged in -- e.g. after a power outage)..."
sudo usermod -aG dialout "$USER" 2>/dev/null || true

# Grant immediate access for THIS session too (group membership above only
# takes effect on next login), so the service can start right now without
# requiring a logout/login first.
for dev in /dev/ttyACM* /dev/hidraw*; do
  [ -e "$dev" ] || continue
  props="$(udevadm info -q property -n "$dev" 2>/dev/null)"
  if echo "$props" | grep -qi "ID_VENDOR_ID=${VID}" && echo "$props" | grep -qi "ID_MODEL_ID=${PID}"; then
    sudo setfacl -m "u:$USER:rw" "$dev" 2>/dev/null || true
  fi
done

# ---------------------------------------------------------------------------
# 3. Install driver + systemd --user service
# ---------------------------------------------------------------------------

log "Installing driver to $INSTALL_DIR ..."
mkdir -p "$INSTALL_DIR"
cp "$REPO_DIR/pichau_display_driver.py" "$INSTALL_DIR/"
chmod +x "$INSTALL_DIR/pichau_display_driver.py"

log "Installing systemd --user service..."
mkdir -p "$HOME/.config/systemd/user"
sed "s#__DRIVER_PATH__#$INSTALL_DIR/pichau_display_driver.py#" \
  "$REPO_DIR/systemd/pichau-display.service.template" > "$HOME/.config/systemd/user/$SERVICE_NAME"

systemctl --user daemon-reload
systemctl --user enable "$SERVICE_NAME"
# `restart` (not `start`) so re-running this script after an update actually
# picks up the new driver code -- `enable --now` is a no-op on an already
# running service and would silently keep the old process alive.
systemctl --user restart "$SERVICE_NAME"

log "Enabling linger (so the service survives reboots even without you logging in)..."
sudo loginctl enable-linger "$USER"

echo
log "Install complete."
echo
sleep 2
systemctl --user status "$SERVICE_NAME" --no-pager -l || true
echo
log "If the display doesn't light up:"
echo "    - Make sure the pump's USB cable is plugged in (lsusb | grep ${VID}:${PID})"
echo "    - Check logs:  journalctl --user -u $SERVICE_NAME -f"
echo "    - If this is the very first install and the service shows a permission"
echo "      error, log out and back in once (group membership needs a fresh"
echo "      session) -- after that it will work on every boot automatically,"
echo "      even without logging in."
