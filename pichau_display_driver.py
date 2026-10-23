#!/usr/bin/env python3
"""
pichau-aqua-240x-linux-driver
Unofficial Linux driver for the pump display of the Pichau Aqua 240X AIO liquid
cooler (and likely rebrands using the same QinHeng/WCH "Temp-DISP" chip,
VID:PID 1A86:484A).

There is no official Linux driver for this device. The Windows-only app
("PC SmartMonitor LED" / Lineng Tech) was reverse engineered (decompiled with
Ghidra) to recover the wire protocol. See docs/PROTOCOL.md for the full
write-up.

This script:
  - Auto-detects the device by VID:PID (works even if it enumerates as
    /dev/ttyACM0, /dev/ttyACM1, ... -- order is not assumed).
  - Reads real CPU temperature/frequency/utilization and RAM usage from the
    Linux kernel (works on any distro, no root required for reading).
  - Reads real GPU stats, trying NVIDIA (nvidia-smi) first, then AMD
    (amdgpu sysfs). If neither is available, GPU fields are sent as 0 rather
    than crashing -- the pump display just won't show a meaningful GPU number.
  - Sends an update once a second, matching the interval used by the
    original Windows app (found in the decompiled binary). GPU reads are
    cached for a couple of seconds internally, since querying nvidia-smi is
    a subprocess call and doesn't need to happen every single tick.

No proprietary code, binaries, or copyrighted material from the original
Windows application is included in this project -- only the protocol
knowledge derived from analyzing it, which is used here to implement an
independent, from-scratch client.
"""

import argparse
import glob
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

try:
    import fcntl
    import termios
except ImportError:
    fcntl = None
    termios = None

try:
    import serial
    try:
        from serial.tools import list_ports
    except ImportError:
        list_ports = None
except ImportError:
    serial = None
    list_ports = None

VID = 0x1A86
PID = 0x484A

FRAME_LEN = 23
XOR_KEY = 0x02

GPU_CACHE_SECONDS = 2.0  # how long a GPU read is reused before querying again


def _clamp(value, lo, hi):
    """Clamp a sensor reading into a valid range instead of letting an
    out-of-range value (e.g. a negative temperature from a flaky sensor)
    silently wrap around when packed into an unsigned field."""
    return max(lo, min(hi, int(value)))


def build_frame(cpu_temp, cpu_fan, cpu_util, cpu_freq,
                 gpu_util, gpu_freq, gpu_vram_used, gpu_vram_total,
                 gpu_fan, gpu_temp, ram_usage, connected=True):
    """Build the 23-byte frame and apply the obfuscation XOR, matching the
    protocol reconstructed from the original Windows app's binary."""
    cpu_temp = _clamp(cpu_temp, 0, 0xFF)
    cpu_fan = _clamp(cpu_fan, 0, 0xFFFF)
    cpu_util = _clamp(cpu_util, 0, 100)
    cpu_freq = _clamp(cpu_freq, 0, 0xFFFF)
    gpu_util = _clamp(gpu_util, 0, 100)
    gpu_freq = _clamp(gpu_freq, 0, 0xFFFF)
    gpu_vram_used = _clamp(gpu_vram_used, 0, 0xFFFFFFFF)
    gpu_vram_total = _clamp(gpu_vram_total, 0, 0xFFFFFFFF)
    gpu_fan = _clamp(gpu_fan, 0, 0xFFFF)
    gpu_temp = _clamp(gpu_temp, 0, 0xFF)
    ram_usage = _clamp(ram_usage, 0, 100)

    frame = bytearray()
    frame.append(0x74)                          # [0] magic 't'
    frame.append(1 if connected else 0)          # [1] connected flag
    frame.append(cpu_temp)                       # [2] CPU temp (C)
    frame += struct.pack(">H", cpu_fan)          # [3:5] CPU fan RPM
    frame.append(cpu_util)                       # [5] CPU util %
    frame += struct.pack(">H", cpu_freq)         # [6:8] CPU freq MHz
    frame.append(gpu_util)                       # [8] GPU util %
    frame += struct.pack(">H", gpu_freq)         # [9:11] GPU freq MHz
    frame += struct.pack(">I", gpu_vram_used)    # [11:15]
    frame += struct.pack(">I", gpu_vram_total)   # [15:19]
    frame += struct.pack(">H", gpu_fan)          # [19:21] GPU fan RPM
    frame.append(gpu_temp)                       # [21] GPU temp (C)
    frame.append(ram_usage)                      # [22] RAM usage %

    assert len(frame) == FRAME_LEN

    obf = bytearray(frame[:2])
    for b in frame[2:]:
        obf.append(b ^ XOR_KEY)
    return bytes(obf)


# --------------------------------------------------------------------------
# Device discovery
# --------------------------------------------------------------------------

def find_serial_port():
    """Find the serial device for the Pichau Aqua 240X pump display.
    First tries pyserial's list_ports if installed, then falls back to
    inspecting /sys/class/tty on Linux (zero external dependencies)."""
    if list_ports is not None:
        try:
            for p in list_ports.comports():
                if p.vid == VID and p.pid == PID:
                    return p.device
        except Exception:
            pass

    # Native /sys discovery for Linux (zero dependencies)
    try:
        tty_dir = Path("/sys/class/tty")
        if tty_dir.is_dir():
            for tty in sorted(tty_dir.glob("tty*")):
                try:
                    cur = tty.resolve()
                    for _ in range(6):
                        cur = cur.parent
                        v_file = cur / "idVendor"
                        p_file = cur / "idProduct"
                        if v_file.exists() and p_file.exists():
                            vid_val = int(v_file.read_text().strip(), 16)
                            pid_val = int(p_file.read_text().strip(), 16)
                            if vid_val == VID and pid_val == PID:
                                dev_path = f"/dev/{tty.name}"
                                if Path(dev_path).exists():
                                    return dev_path
                            break
                except (OSError, ValueError):
                    continue
    except Exception:
        pass

    return None


def find_hidraw():
    for node in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        uevent_path = f"{node}/device/uevent"
        try:
            with open(uevent_path) as f:
                content = f.read()
        except OSError:
            continue
        if f"{VID:04x}".upper() in content.upper() and f"{PID:04x}".upper() in content.upper():
            return f"/dev/{node.rsplit('/', 1)[-1]}"
    return None


# --------------------------------------------------------------------------
# CPU sensors (vendor-agnostic: Intel coretemp, AMD k10temp/zenpower,
# generic fallback). These are all stateless, so they're plain functions
# rather than methods.
# --------------------------------------------------------------------------

_CPU_HWMON_CANDIDATES = (
    ("coretemp", ("Package id 0", "Tdie", "Tctl")),  # Intel
    ("k10temp", ("Tctl", "Tdie", "Tccd1")),           # AMD Ryzen/EPYC
    ("zenpower", ("Tdie", "Tctl")),                    # AMD (out-of-tree driver)
)


def _read_cpu_hwmon_temp():
    """Look for a CPU temperature sensor among the known vendor-specific
    hwmon drivers (see _CPU_HWMON_CANDIDATES). Returns None if none match,
    so the caller can fall back to a generic sensor."""
    for hw in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            with open(f"{hw}/name") as f:
                name = f.read().strip()
        except OSError:
            continue
        for driver_name, labels in _CPU_HWMON_CANDIDATES:
            if name != driver_name:
                continue
            for label_path in glob.glob(f"{hw}/temp*_label"):
                try:
                    with open(label_path) as f:
                        label = f.read().strip()
                except OSError:
                    continue
                if label in labels:
                    input_path = label_path.replace("_label", "_input")
                    try:
                        with open(input_path) as f:
                            return int(f.read().strip()) // 1000
                    except (OSError, ValueError):
                        continue
            # driver matched but no labeled entry found (e.g. coretemp with
            # no per-package label on some kernels) -- fall back to temp1_input
            try:
                with open(f"{hw}/temp1_input") as f:
                    return int(f.read().strip()) // 1000
            except (OSError, ValueError):
                continue
    return None


def read_cpu_temp():
    temp = _read_cpu_hwmon_temp()
    if temp is not None:
        return temp
    # Last-resort fallback: acpitz (present on virtually every x86 board,
    # less accurate than a real per-core sensor but better than nothing).
    for hw in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            with open(f"{hw}/name") as f:
                name = f.read().strip()
        except OSError:
            continue
        if name == "acpitz":
            try:
                with open(f"{hw}/temp1_input") as f:
                    return int(f.read().strip()) // 1000
            except (OSError, ValueError):
                pass
    return 0


def read_cpu_freq_mhz():
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("cpu MHz"):
                    return int(float(line.split(":")[1].strip()))
    except OSError:
        pass
    return 0


def read_ram_usage_percent():
    meminfo = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":")
                meminfo[k] = int(v.strip().split()[0])
    except OSError:
        return 0
    total = meminfo.get("MemTotal", 0)
    avail = meminfo.get("MemAvailable", 0)
    if total <= 0:
        return 0
    return int(100 * (total - avail) / total)


# --------------------------------------------------------------------------
# GPU sensors (NVIDIA via nvidia-smi, AMD via amdgpu sysfs). Also stateless
# on their own -- backend selection and caching live in SensorReader below.
# --------------------------------------------------------------------------

_EMPTY_GPU_STATS = {"gpu_temp": 0, "gpu_util": 0, "gpu_freq": 0,
                     "gpu_vram_used": 0, "gpu_vram_total": 0, "gpu_fan": 0}


def _read_gpu_nvidia():
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=temperature.gpu,utilization.gpu,clocks.gr,memory.used,memory.total,fan.speed",
                "--format=csv,noheader,nounits",
            ],
            timeout=2, stderr=subprocess.DEVNULL,
        ).decode().strip()
        temp, util, clock, mem_used, mem_total, fan = [x.strip() for x in out.split(",")]
        fan_rpm = 0 if fan in ("[N/A]", "N/A") else int(fan)
        return {
            "gpu_temp": int(temp), "gpu_util": int(util), "gpu_freq": int(clock),
            "gpu_vram_used": int(mem_used), "gpu_vram_total": int(mem_total),
            "gpu_fan": fan_rpm,
        }
    except Exception:
        return None


def _find_amdgpu_hwmon():
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]*/device")):
        vendor_path = f"{card}/vendor"
        try:
            with open(vendor_path) as f:
                vendor = f.read().strip()
        except OSError:
            continue
        if vendor != "0x1002":  # AMD PCI vendor ID
            continue
        hwmons = glob.glob(f"{card}/hwmon/hwmon*")
        if hwmons:
            return card, hwmons[0]
    return None, None


def _read_gpu_amd():
    card, hwmon = _find_amdgpu_hwmon()
    if not card:
        return None
    result = dict(_EMPTY_GPU_STATS)
    try:
        with open(f"{hwmon}/temp1_input") as f:
            result["gpu_temp"] = int(f.read().strip()) // 1000
    except (OSError, ValueError):
        pass
    try:
        with open(f"{card}/gpu_busy_percent") as f:
            result["gpu_util"] = int(f.read().strip())
    except (OSError, ValueError):
        pass
    try:
        # Not all amdgpu kernel versions expose freq1_input (some only
        # expose the text-based pp_dpm_sclk table); when it's missing this
        # silently stays 0 rather than failing the whole GPU read.
        with open(f"{hwmon}/freq1_input") as f:
            result["gpu_freq"] = int(f.read().strip()) // 1_000_000
    except (OSError, ValueError):
        pass
    try:
        with open(f"{hwmon}/fan1_input") as f:
            result["gpu_fan"] = int(f.read().strip())
    except (OSError, ValueError):
        pass
    try:
        with open(f"{card}/mem_info_vram_used") as f:
            result["gpu_vram_used"] = int(f.read().strip()) // (1024 * 1024)
        with open(f"{card}/mem_info_vram_total") as f:
            result["gpu_vram_total"] = int(f.read().strip()) // (1024 * 1024)
    except (OSError, ValueError):
        pass
    return result


class SensorReader:
    """Holds the small bits of state that CPU/GPU reads need across calls:
    the previous /proc/stat sample (for the CPU utilization delta) and a
    cache of the last GPU read (so the 1-second display loop doesn't spawn
    `nvidia-smi` on every single tick -- see GPU_CACHE_SECONDS).

    Stateless reads (temperature, frequency, RAM) stay as plain module-level
    functions above; only what actually needs to remember something between
    calls lives here. Create one instance and reuse it for the life of the
    process -- don't build a new one per iteration, or the utilization delta
    and the GPU cache both reset every time.
    """

    def __init__(self, gpu_cache_seconds=GPU_CACHE_SECONDS):
        self._cpu_util_prev = None
        self._gpu_backend = None
        self._gpu_cache = None
        self._gpu_cache_at = None
        self.gpu_cache_seconds = gpu_cache_seconds

    def read_cpu_util_percent(self):
        try:
            with open("/proc/stat") as f:
                parts = f.readline().split()
        except OSError:
            return 0
        vals = list(map(int, parts[1:]))
        idle = vals[3] + vals[4]
        total = sum(vals)
        prev = self._cpu_util_prev
        self._cpu_util_prev = (idle, total)
        if prev is None:
            return 0
        prev_idle, prev_total = prev
        d_total = total - prev_total
        d_idle = idle - prev_idle
        if d_total <= 0:
            return 0
        return int(100 * (d_total - d_idle) / d_total)

    def read_gpu_stats(self, now=None):
        now = time.monotonic() if now is None else now
        if self._gpu_cache is not None and (now - self._gpu_cache_at) < self.gpu_cache_seconds:
            return self._gpu_cache
        stats = self._read_gpu_uncached()
        self._gpu_cache = stats
        self._gpu_cache_at = now
        return stats

    def _read_gpu_uncached(self):
        if self._gpu_backend in (None, "nvidia"):
            stats = _read_gpu_nvidia()
            if stats is not None:
                self._gpu_backend = "nvidia"
                return stats
        if self._gpu_backend in (None, "amd"):
            stats = _read_gpu_amd()
            if stats is not None:
                self._gpu_backend = "amd"
                return stats
        self._gpu_backend = "none"
        return dict(_EMPTY_GPU_STATS)


# --------------------------------------------------------------------------
# Main loop and serial engine
# --------------------------------------------------------------------------

class RawSerialPort:
    """Minimal POSIX serial port implementation using the standard library
    (termios, fcntl, os). Eliminates the hard dependency on pyserial so the
    driver survives OS updates, Python minor-version upgrades, and runs on
    minimal/immutable distributions without package-management issues."""

    def __init__(self, port, baudrate=1000000):
        if termios is None or fcntl is None:
            raise OSError("termios and fcntl are required for RawSerialPort (Linux/POSIX only)")
        self.port = port
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            attrs = termios.tcgetattr(self.fd)
            # raw input: disable break, CR/NL mapping, parity check, strip, software flow control
            attrs[0] &= ~(termios.IGNBRK | termios.BRKINT | termios.PARMRK | termios.ISTRIP |
                          termios.INLCR | termios.IGNCR | termios.ICRNL | termios.IXON | termios.IXOFF)
            # raw output: disable post-processing
            attrs[1] &= ~termios.OPOST
            # 8N1, local, enable receiver, disable hardware flow control
            attrs[2] &= ~(termios.CSIZE | termios.PARENB | termios.CSTOPB | getattr(termios, "CRTSCTS", 0))
            attrs[2] |= (termios.CS8 | termios.CREAD | termios.CLOCAL)
            # raw local: disable echo, canonical mode, signals, extended input processing
            attrs[3] &= ~(termios.ECHO | termios.ECHONL | termios.ICANON | termios.ISIG | termios.IEXTEN)
            # baud rate
            speed = getattr(termios, f"B{baudrate}", getattr(termios, "B1000000", 1000000))
            attrs[4] = speed  # ispeed
            attrs[5] = speed  # ospeed
            termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
            # restore blocking mode for synchronous writes
            flags = fcntl.fcntl(self.fd, fcntl.F_GETFL)
            fcntl.fcntl(self.fd, fcntl.F_SETFL, flags & ~os.O_NONBLOCK)
        except Exception:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
            raise

    def write(self, data):
        if self.fd is None:
            raise OSError("Port is closed")
        total_sent = 0
        while total_sent < len(data):
            sent = os.write(self.fd, data[total_sent:])
            if sent == 0:
                raise OSError("write returned 0 bytes")
            total_sent += sent
        return total_sent

    def flush(self):
        if self.fd is not None:
            try:
                termios.tcdrain(self.fd)
            except OSError:
                pass

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


def _open_serial(serial_module, port):
    if serial_module is not None:
        try:
            return serial_module.Serial(
                port=port, baudrate=1000000,
                bytesize=serial_module.EIGHTBITS, parity=serial_module.PARITY_NONE,
                stopbits=serial_module.STOPBITS_ONE, xonxoff=False, rtscts=False, dsrdtr=False,
                timeout=1,
            )
        except Exception:
            pass
    return RawSerialPort(port=port, baudrate=1000000)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="force a specific device path (default: auto-detect by VID:PID)")
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between updates (default: 1.0, matches the original app)")
    args = ap.parse_args()

    if args.interval <= 0:
        print("ERROR: --interval must be greater than 0.", file=sys.stderr)
        sys.exit(1)

    port = args.port or find_serial_port()
    while not port:
        print("Device not found (VID:PID 1a86:484a). Waiting for device...", file=sys.stderr)
        time.sleep(2)
        port = args.port or find_serial_port()

    ser = None
    while ser is None:
        try:
            print(f"Opening {port} @ 1000000 baud...")
            ser = _open_serial(serial, port)
        except Exception as e:
            print(f"Failed to open {port} ({e}), retrying in 2s...", file=sys.stderr)
            time.sleep(2)
            port = args.port or find_serial_port()
            while not port:
                print("Device not found (VID:PID 1a86:484a). Waiting for device...", file=sys.stderr)
                time.sleep(2)
                port = args.port or find_serial_port()

    sensors = SensorReader()
    sensors.read_cpu_util_percent()  # discard first sample, needs a baseline delta
    print("Driver running. Ctrl+C to stop.")
    try:
        while True:
            cpu_temp = read_cpu_temp()
            cpu_freq = read_cpu_freq_mhz()
            cpu_util = sensors.read_cpu_util_percent()
            ram_usage = read_ram_usage_percent()
            gpu = sensors.read_gpu_stats()

            frame = build_frame(
                cpu_temp=cpu_temp, cpu_fan=0, cpu_util=cpu_util, cpu_freq=cpu_freq,
                gpu_util=gpu["gpu_util"], gpu_freq=gpu["gpu_freq"],
                gpu_vram_used=gpu["gpu_vram_used"], gpu_vram_total=gpu["gpu_vram_total"],
                gpu_fan=gpu["gpu_fan"], gpu_temp=gpu["gpu_temp"], ram_usage=ram_usage,
            )
            try:
                ser.write(frame)
                ser.flush()
            except Exception as e:
                print(f"\nWrite failed ({e}), reconnecting...", file=sys.stderr)
                if ser is not None:
                    try:
                        ser.close()
                    except Exception:
                        pass
                    ser = None
                time.sleep(2)
                while ser is None:
                    new_port = args.port or find_serial_port()
                    if not new_port:
                        print("Device not found, retrying...", file=sys.stderr)
                        time.sleep(args.interval)
                        continue
                    try:
                        ser = _open_serial(serial, new_port)
                    except Exception as open_err:
                        print(f"Reopen failed ({open_err}), retrying...", file=sys.stderr)
                        time.sleep(2)
                        continue
                continue

            print(f"\rCPU {cpu_temp}C {cpu_util}% {cpu_freq}MHz | "
                  f"GPU {gpu['gpu_temp']}C {gpu['gpu_util']}% | RAM {ram_usage}%   ",
                  end="", flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopping (port will close, display should go blank -- that's expected).")
    finally:
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
