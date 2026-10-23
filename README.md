# pichau-aqua-240x-linux-driver

[![CI](https://github.com/alexpedrozawd/pichau-aqua-240x-linux-driver/actions/workflows/ci.yml/badge.svg)](https://github.com/alexpedrozawd/pichau-aqua-240x-linux-driver/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Unofficial Linux driver for the pump display of the **Pichau Aqua 240X** AIO liquid cooler.

There is no official Linux driver for this device — the manufacturer only ships a Windows app
("PC SmartMonitor LED"). Without it, the pump's little display gets stuck showing **"88"** forever.
This project reverse-engineers the official Windows app's communication protocol and reimplements
it from scratch as a small, independent Python driver, so the display can show real CPU/GPU stats
on Linux.

*(Português: veja [README.pt-BR.md](README.pt-BR.md) para a versão em português.)*

## Is this for me?

This was built and tested against a **Pichau Aqua 240X**. The pump's display chip is a
QinHeng/WCH "Temp-DISP" (USB `1a86:484a`). If your cooler uses the exact same chip — which happens
with rebrands, since the manufacturer (Guangzhou Haiji Intelligent Technology) is an OEM/ODM that
white-labels this display for multiple resellers — this driver will very likely work for you too.
Check with:

```bash
lsusb | grep -i 1a86
```

If you get a line back, you're in business. If not, this driver won't help (but the
[protocol write-up](docs/PROTOCOL.md) might still save you time if you're reverse-engineering a
different device with the same chip family).

## Tested on

Being upfront about this rather than just claiming broad compatibility:

| Component | Confirmed working | Implemented, not personally verified |
|---|---|---|
| Distro | Ubuntu 24.04 LTS | Debian, Mint, Pop!_OS, Fedora, RHEL/CentOS Stream, Arch, Manjaro, EndeavourOS, openSUSE, Alpine (any systemd-based distro `install.sh` detects a package manager for) |
| CPU | Intel (via `coretemp`) | AMD (`k10temp`/`zenpower`) |
| GPU | NVIDIA (`nvidia-smi`) | AMD (`amdgpu` sysfs) |

The "not personally verified" column is written correctly to the best of the author's knowledge of
how those systems work (matching real hwmon driver names, real package names per distro, etc.), and
there's no known reason it wouldn't work — but it hasn't been run on that actual hardware/distro.
**If you try it on something from that column, a report either way (worked / didn't work) in a
GitHub issue is genuinely useful** — see [CONTRIBUTING.md](CONTRIBUTING.md).

## What it does

- Detects the display automatically (by USB vendor/product ID, not by a fixed device path, so it
  keeps working even if the device enumerates under a different name).
- Reads **real** CPU temperature, frequency, utilization, and RAM usage from the Linux kernel.
- Reads **real** GPU temperature/utilization/clock/VRAM/fan — tries NVIDIA first (`nvidia-smi`),
  falls back to AMD (`amdgpu` sysfs) automatically. No GPU, or an unsupported one? The driver still
  runs fine, it just sends `0` for the GPU fields.
- Sends an update once a second — the same interval the original Windows app uses (confirmed by
  decompiling it).
- Runs as a background service that starts on boot and keeps itself alive.

## Install

```bash
git clone https://github.com/alexpedrozawd/pichau-aqua-240x-linux-driver.git
cd pichau-aqua-240x-linux-driver
./install.sh
```

`install.sh` is designed to work on any systemd-based distro from ~2020 onward (Debian, Ubuntu,
Linux Mint, Pop!_OS, Fedora, RHEL/CentOS Stream, Arch, Manjaro, EndeavourOS, openSUSE, and others).
It detects your package manager (`apt`, `dnf`, `yum`, `pacman`, `zypper`, or `apk`) and:

1. Installs `python3` (and optionally `pyserial`, though the driver features a built-in
   zero-dependency fallback using standard library `termios`/`fcntl`/`os`).
2. Installs a `udev` rule so your user can access the device without `sudo`, both right now and
   after future reboots.
3. Installs the driver and a `systemd --user` service that starts it automatically.

You will be asked for your `sudo` password — it's needed for exactly three things: installing
missing system packages, writing the `udev` rule, and adding your user to the `dialout` group. The
script never runs as root itself, and it doesn't touch anything outside those three steps.

**Nothing from the original Windows application is included or required.** Only the protocol
knowledge derived from analyzing it (documented in [docs/PROTOCOL.md](docs/PROTOCOL.md)) was used
to write this independent client.

### Uninstall

```bash
./uninstall.sh
```

Removes the service, the installed driver files, and the `udev` rule. Leaves `python3`/`pyserial`
and your `dialout` group membership alone (those are general-purpose and not this project's to take
away).

## Reliability: does it survive reboots and power outages?

Yes — that was a hard requirement while building this, not an afterthought. Three things make it
work:

1. **`systemd --user` service, `enabled` + `Restart=always`.** If the driver crashes or the USB
   device is temporarily unavailable, systemd restarts it automatically every 5 seconds until it
   succeeds.
2. **`loginctl enable-linger`**, applied automatically by `install.sh`. Normally a `--user` systemd
   service only runs while you're logged in. Linger tells `systemd` to start your user's service
   manager at boot regardless of whether you ever log in — which matters a lot after a power outage
   where nobody is around to open a session.
3. **A `udev` rule that doesn't depend on an active desktop session.** The naive way to grant device
   permissions (`TAG+="uaccess"` alone) only applies while a real login/seat session is active. On a
   cold boot with no one logged in, that alone would leave the service unable to open the device.
   `install.sh` sets `MODE="0666"` and configures the `dialout` group, ensuring the device is
   accessible by background user services even on cold boots before any interactive login.
4. **Zero external dependencies / OS update resilience.** The driver includes a native POSIX serial
   implementation using Python's standard library (`termios`, `fcntl`, `os`), eliminating hard
   dependencies on `pyserial`. System updates, Python minor-version upgrades (e.g. 3.14 -> 3.15), and
   immutable distributions (Fedora Atomic / Bazzite) will not break the driver or its background service.

Net effect: unplug the power, plug it back in, the machine boots, and — once Linux itself has
booted and the desktop/USB subsystem is up — the display starts showing real stats again with no
one touching a keyboard.

One caveat that's just how Linux group permissions work everywhere: if this is your *very first*
install, the `dialout` group membership only takes full effect after your **next login** (or
reboot). `install.sh` works around this for the *current* session with a one-time ACL grant, so the
service starts working immediately after install too — but if you see a permission error on first
run, log out and back in once, and it's permanent from then on.

## How the monitoring works

Once running, the driver loops forever (until stopped) doing this, once per second:

1. Read CPU temperature (`/sys/class/hwmon`, tries Intel `coretemp` then AMD `k10temp`/`zenpower`,
   falls back to the generic `acpitz` sensor if neither is found), frequency (`/proc/cpuinfo`),
   utilization (`/proc/stat` delta), and RAM usage (`/proc/meminfo`) — all read directly from the
   kernel, no extra packages needed.
2. Read GPU stats via `nvidia-smi` if present, or the `amdgpu` kernel driver's sysfs files
   otherwise.
3. Pack all of that into the 23-byte frame the display expects (see
   [docs/PROTOCOL.md](docs/PROTOCOL.md)), obfuscate it the same way the original app does, and write
   it to the device's serial port.
4. Print a one-line status to the log (`journalctl --user -u pichau-display.service -f`) and sleep
   1 second.

If the write fails (e.g. you unplugged the cable), it closes the port, waits, and tries to
reconnect — it does not crash or need to be restarted manually.

## Manual testing / advanced usage

`tools/test_frame.py` sends one specific value (or loops sending it) without touching the running
service — handy for confirming the display responds, or for debugging a device that isn't the
Aqua 240X but shares the same chip:

```bash
python3 tools/test_frame.py --scan                         # where is the device?
python3 tools/test_frame.py --cpu-temp 42 --gpu-temp 55     # send once
python3 tools/test_frame.py --cpu-temp 42 --gpu-temp 55 --loop   # send every second until Ctrl+C
```

The main driver also runs standalone if you don't want the systemd service:

```bash
python3 pichau_display_driver.py
```

## Running the test suite

```bash
pip install pytest   # or: sudo apt install python3-pytest / equivalent for your distro
python3 -m pytest tests/
```

The tests cover the frame-building/clamping logic and the stateful sensor reader, and don't need
the pump display (or any particular hardware) to run. They're also run automatically on every push
via [GitHub Actions](.github/workflows/ci.yml), alongside `shellcheck` on the installer scripts.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) — the most valuable thing right now is trying this on
hardware/distros outside the "confirmed working" row in the table above and reporting back either
way. Changes are tracked in [CHANGELOG.md](CHANGELOG.md).

## Troubleshooting

- **Nothing happens / display stays on "88":** confirm the device shows up (`lsusb | grep 1a86`)
  and that `/dev/ttyACM*` exists (`ls /dev/ttyACM*`). If you only see `/dev/hidraw*` and no
  `/dev/ttyACM*`, your kernel may not have the USB CDC-ACM driver loaded — check `dmesg | tail`
  after plugging the cable in.
- **Permission denied:** see the reliability section above — log out/in once after the first
  install.
- **Service isn't running:** `systemctl --user status pichau-display.service` and
  `journalctl --user -u pichau-display.service -f` for logs.
- **GPU numbers always show 0:** you're either on an unsupported GPU vendor (only NVIDIA and AMD
  are implemented) or `nvidia-smi`/the `amdgpu` driver isn't available in your environment.

## Disclaimer

This is an independent, unofficial project, not affiliated with Pichau, the display's OEM
manufacturer, or the author of the original Windows application. It was built by observing how a
legally purchased device communicates over USB and reverse-engineering the accompanying software
for interoperability purposes, which is standard practice in the open-source hardware community
(see [OpenRGB](https://openrgb.org/), [liquidctl](https://github.com/liquidctl/liquidctl), and
similar projects). No proprietary code or binaries are included.

Provided as-is, with no warranty. Sending malformed data to a USB device is very unlikely to damage
anything (this protocol only controls what a small numeric display shows), but you're using this at
your own risk.

## License

[MIT](LICENSE)
