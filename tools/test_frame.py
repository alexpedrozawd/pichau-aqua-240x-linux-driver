#!/usr/bin/env python3
"""
Manual test tool for the Pichau Aqua 240X pump display protocol. Sends one
frame with specific values (or loops sending it) without touching the
background service -- handy for confirming the display responds at all, or
for probing a different device that shares the same chip. See
../docs/PROTOCOL.md for the full protocol write-up.
"""

import argparse
import os
import sys
import time

# Reuse the same build_frame()/device-discovery code the real driver uses,
# instead of keeping a second copy here that could silently drift out of
# sync with it (e.g. a protocol fix or the value-clamping logic added to
# the main driver would otherwise never make it into this tool).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pichau_display_driver import (  # noqa: E402
    VID, PID, build_frame, find_serial_port, find_hidraw,
)


def scan():
    print(f"=== Looking for the device (VID:PID = {VID:04x}:{PID:04x}) ===")
    serial_dev = find_serial_port()
    print(f"  [serial] found at {serial_dev}" if serial_dev else
          "  [serial] not found (no ttyUSB*/ttyACM* with this VID:PID)")
    hidraw_dev = find_hidraw()
    print(f"  [hidraw] found at {hidraw_dev}" if hidraw_dev else "  [hidraw] not found")
    if not serial_dev and not hidraw_dev:
        print("\nNothing found. Check 'lsusb | grep -i 1a86' to confirm the device is")
        print("physically connected and recognized by the kernel.")
    return serial_dev, hidraw_dev


def send_via_serial(port, payload):
    import serial
    print(f"Opening {port} @ 1000000 baud, 8N1, no flow control...")
    with serial.Serial(
        port=port, baudrate=1000000, bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE,
        xonxoff=False, rtscts=False, dsrdtr=False, timeout=1,
    ) as ser:
        n = ser.write(payload)
        ser.flush()
        print(f"Wrote {n} bytes via serial: {payload.hex(' ')}")


def send_via_hidraw(path, payload):
    # Format used during the original HID probing: 0x00 prefix + payload, up to 64 bytes.
    report = (bytes([0x00]) + payload).ljust(65, b"\x00")
    print(f"Opening {path} (HID mode, speculative)...")
    with open(path, "wb") as f:
        n = f.write(report)
        print(f"Wrote {n} bytes via hidraw: {report.hex(' ')}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scan", action="store_true", help="only report where the device was found, send nothing")
    ap.add_argument("--dry-run", action="store_true", help="build and print the frame, don't write anywhere")
    ap.add_argument("--transport", choices=["auto", "serial", "hidraw"], default="auto")
    ap.add_argument("--port", help="force a specific device path (e.g. /dev/ttyACM0 or /dev/hidraw0)")
    ap.add_argument("--loop", action="store_true", help="resend every 1s (Ctrl+C to stop)")
    ap.add_argument("--cpu-temp", type=int, default=42)
    ap.add_argument("--gpu-temp", type=int, default=55)
    ap.add_argument("--cpu-fan", type=int, default=1200)
    ap.add_argument("--gpu-fan", type=int, default=1400)
    ap.add_argument("--cpu-util", type=int, default=10)
    ap.add_argument("--gpu-util", type=int, default=5)
    ap.add_argument("--cpu-freq", type=int, default=4200)
    ap.add_argument("--gpu-freq", type=int, default=1800)
    ap.add_argument("--gpu-vram-used", type=int, default=1024)
    ap.add_argument("--gpu-vram-total", type=int, default=16311)
    ap.add_argument("--ram-usage", type=int, default=25)
    args = ap.parse_args()

    if args.scan:
        scan()
        return

    payload = build_frame(
        cpu_temp=args.cpu_temp, cpu_fan=args.cpu_fan, cpu_util=args.cpu_util, cpu_freq=args.cpu_freq,
        gpu_util=args.gpu_util, gpu_freq=args.gpu_freq, gpu_vram_used=args.gpu_vram_used,
        gpu_vram_total=args.gpu_vram_total, gpu_fan=args.gpu_fan, gpu_temp=args.gpu_temp,
        ram_usage=args.ram_usage,
    )
    print(f"Frame built ({len(payload)} bytes): {payload.hex(' ')}")

    if args.dry_run:
        return

    port = args.port
    transport = args.transport

    if transport == "auto":
        serial_dev, hidraw_dev = scan()
        if serial_dev:
            transport, port = "serial", serial_dev
        elif hidraw_dev:
            transport, port = "hidraw", hidraw_dev
        else:
            print("No transport found. Use --port to force a path.")
            sys.exit(1)
    elif not port:
        port = find_serial_port() if transport == "serial" else find_hidraw()
        if not port:
            print(f"No device found for transport '{transport}'. Use --port.")
            sys.exit(1)

    def send_once():
        if transport == "serial":
            send_via_serial(port, payload)
        else:
            send_via_hidraw(port, payload)

    send_once()
    if args.loop:
        print("Resending every 1s. Ctrl+C to stop.")
        try:
            while True:
                time.sleep(1)
                send_once()
        except KeyboardInterrupt:
            print("\nStopped.")


if __name__ == "__main__":
    main()
