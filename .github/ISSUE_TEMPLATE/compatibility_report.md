---
name: Compatibility report
about: Confirm (or report a problem with) this driver on hardware/distro combinations beyond Ubuntu 24.04 + Intel + NVIDIA
title: "[Compat] "
labels: compatibility
---

Even a "worked perfectly, no issues" report is genuinely useful -- it's what moves a row from
"implemented, not personally verified" to "confirmed working" in the README.

**Distro + version:** (e.g. Fedora 40, Arch as of 2026-07, Debian 12...)

**CPU:** (Intel / AMD, model if you know it)

**GPU:** (NVIDIA / AMD / none, model if you know it)

**Did `install.sh` run without errors?**

**Did the pump display start showing real numbers?**

**If something didn't work, please paste:**
```
journalctl --user -u pichau-display.service -n 50
```
