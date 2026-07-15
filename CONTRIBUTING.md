# Contributing

Thanks for considering contributing. This is a small, single-purpose driver,
so the bar for contributing is low, but here's what's useful to know.

## The most valuable thing you can contribute right now

This has only been tested on **Ubuntu 24.04 LTS, Intel CPU, NVIDIA GPU** (see
the README's "Tested on" section). The AMD sensor paths (`k10temp`,
`zenpower`, `amdgpu` sysfs) and the non-`apt` branches of `install.sh`
(`dnf`/`yum`/`pacman`/`zypper`/`apk`) were written correctly to the best of
the author's knowledge, but never run on real AMD hardware or a non-Debian
distro.

**If you run this successfully (or unsuccessfully) on hardware/distro
combinations other than the tested one, please open an issue** saying what
worked and what didn't, even if everything worked perfectly. That
confirmation is genuinely useful and will get folded into the README.

## Reporting a bug

Include:
- Output of `lsusb | grep -i 1a86` (confirms you have the right device)
- Your distro and version
- Output of `journalctl --user -u pichau-display.service -n 50`
- CPU vendor (Intel/AMD) and GPU vendor (NVIDIA/AMD/none)

## Adding support for something new

A few things that are known gaps (see `CHANGELOG.md`'s "Known limitations"
and `docs/PROTOCOL.md`'s "What wasn't reverse-engineered"):

- **Pump fan RPM**: the frame has fields for it (`cpu_fan`, `gpu_fan`) but
  nothing populates them. If you find a `/sys/class/hwmon` source for the
  pump's own fan speed (separate from CPU/GPU fans), wiring it up would be a
  welcome addition.
- **Intel GPU support**: only NVIDIA and AMD are implemented in
  `SensorReader`/`_read_gpu_*`. Intel integrated/Arc GPU stats (via
  `/sys/class/drm` or `intel_gpu_top`) aren't handled.
- **A different display model with the same WCH chip**: if you have a
  cooler that uses the same `1a86:484a` chip but shows different fields (or
  more of them), `docs/PROTOCOL.md` documents the reverse-engineering
  process well enough that comparing your device's behavior against the
  documented frame format should get you most of the way there.

## Before submitting a PR

- `python3 -m pytest tests/` should pass.
- `shellcheck install.sh uninstall.sh` should be clean if you touched either
  script.
- If you change the frame format or add a field, update
  `docs/PROTOCOL.md` too -- code and protocol docs drifting apart is exactly
  the kind of thing this project tries to avoid (see `tools/test_frame.py`
  importing from the main driver instead of keeping its own copy, for the
  same reason).
- No proprietary code, binaries, or material from the original Windows
  application, ever. Only independently-derived protocol knowledge.
