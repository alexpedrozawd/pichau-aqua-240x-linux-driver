# Changelog

All notable changes to this project are documented here. Format loosely
follows [Keep a Changelog](https://keepachangelog.com/), versioning follows
[Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-10-22

### Added
- Native zero-dependency serial communication (`RawSerialPort`) using Python standard library (`termios`, `fcntl`, `os`), eliminating hard dependency on `pyserial`.
- Native Linux device discovery via `/sys/class/tty` traversal for VID `0x1a86` / PID `0x484a` without requiring `pyserial`'s `list_ports`.
- Startup device wait loop and robust reconnection handling in driver to survive boot delays, power outages, and physical USB reconnects without service crash loops.
- `MODE="0666"` in udev rules to ensure reliable device access before user desktop login after cold reboots and power outages.
- Unit tests for `RawSerialPort` and native port discovery.

### Changed
- `install.sh`: `pyserial` is now optional; installation continues gracefully with built-in standard library serial engine if package managers or pip are unavailable.
- `systemd/pichau-display.service.template`: added `StartLimitIntervalSec=0` and tuned restart delay to 3 seconds for continuous recovery.

## [1.0.0] - 2026-07-14

Initial public release.

### Added
- `pichau_display_driver.py`: driver that reads real CPU (Intel `coretemp` /
  AMD `k10temp`/`zenpower`, with an `acpitz` fallback) and GPU (NVIDIA
  `nvidia-smi` / AMD `amdgpu` sysfs) stats and sends them to the pump
  display once a second, matching the original Windows app's cadence.
- `install.sh` / `uninstall.sh`: installer for any systemd-based distro
  (apt/dnf/yum/pacman/zypper/apk), hardened to survive reboots and power
  outages (`systemd --user` + `loginctl enable-linger` + a static `udev`
  rule that doesn't depend on an active desktop session).
- `docs/PROTOCOL.md`: full write-up of the reverse-engineering process and
  the wire format.
- `tools/test_frame.py`: manual frame-sending tool for testing/debugging.
- `tests/`: pytest unit tests for the frame-building/clamping logic and the
  stateful sensor reader (no hardware required to run these).
- `.github/workflows/ci.yml`: runs the test suite on Python 3.8/3.10/3.12
  and `shellcheck` on the installer scripts on every push/PR.
- English and Portuguese (`README.pt-BR.md`) documentation.

### Known limitations (see README's "Tested on" section)
- Verified on real hardware only on Ubuntu 24.04 LTS with an Intel CPU and
  an NVIDIA GPU. The AMD sensor code paths and the non-`apt` package
  manager branches in `install.sh` are implemented correctly to the best of
  the author's knowledge of those systems, but have not been run on real
  AMD hardware or non-Debian-based distros. Reports/PRs confirming (or
  fixing) those paths are very welcome -- see `CONTRIBUTING.md`.
- Pump fan RPM is not read/displayed (always sent as `0`); no source for it
  was implemented.
