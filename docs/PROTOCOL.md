# Protocol reverse-engineering notes

This document describes how the Pichau Aqua 240X pump display's USB protocol was recovered, and
the exact wire format the driver implements. It exists so the next person doesn't have to redo this
work, and so the driver's behavior can be verified against the reasoning that produced it.

## The device

- USB `1a86:484a`, chip identified in `lsusb`/`dmesg` as **QinHeng/WCH "Temp-DISP"**.
- On Linux it enumerates as **both** a HID device (`/dev/hidraw*`) and a CDC-ACM virtual serial port
  (`/dev/ttyACM*`). The official Windows app talks to it exclusively over the serial interface (via
  Qt's `QSerialPort`) — the HID interface appears to be present for other purposes (possibly a
  vendor configuration channel) and is not used by this driver.
- Manufacturer identified via the display's own USB string descriptors and forum research:
  广州海技智能科技有限公司 (Guangzhou Haiji Intelligent Technology), an OEM/ODM — meaning this exact
  chip and protocol likely appears under other brand names too.

## How the protocol was recovered

1. Obtained the official Windows installer (`PCH-AQAX.zip`, "PC SmartMonitor LED") directly from
   Pichau's support after the public download page had been broken (Cloudflare 403) for over a
   year.
2. Extracted it with `innoextract` (Inno Setup installer). The application turned out to be
   **Qt 6 / QML** (`Lineng Tech.exe`), not Electron as initially assumed from researching a sibling
   product.
3. Decompiled the binary with **Ghidra** (headless mode). Key findings, by function:
   - `QSerialPortInfo::vendorIdentifier()`/`productIdentifier()` matched against `0x1A86`/`0x484A`
     to find the right COM port. Opened with **baud rate 1,000,000**, 8 data bits, no parity, 1 stop
     bit, no flow control.
   - A frame-building function (`QByteArray::append` called 23 times) assembles the payload
     described below, then XOR-obfuscates part of it.
   - The function that actually calls `QIODevice::write()` (`slotSendData`, found by walking the
     `Transport` class's `qt_metacall` vtable) does **nothing** beyond that write — no checksum, no
     extra header/footer is added after the XOR step. What gets XORed is exactly what goes on the
     wire.
   - A worker thread refreshes sensor values and sends an update every **1000 ms**
     (`QThread::msleep(1000)`) — this driver uses the same interval.
4. Verified empirically against real hardware: sending a frame with a specific CPU/GPU temperature
   byte made the physical display show that exact number.

## Wire format

23-byte frame, all multi-byte fields **big-endian**:

| Offset  | Size | Field                          |
|---------|------|---------------------------------|
| `[0]`   | 1    | Magic byte, always `0x74` (`'t'`) |
| `[1]`   | 1    | "Connected" flag (`0` or `1`)   |
| `[2]`   | 1    | CPU temperature (°C)            |
| `[3:5]` | 2    | CPU fan speed (RPM)              |
| `[5]`   | 1    | CPU utilization (%)              |
| `[6:8]` | 2    | CPU frequency (MHz)              |
| `[8]`   | 1    | GPU utilization (%)              |
| `[9:11]`| 2    | GPU frequency (MHz)              |
| `[11:15]`| 4   | GPU VRAM used (MB)               |
| `[15:19]`| 4   | GPU VRAM total (MB)              |
| `[19:21]`| 2   | GPU fan speed (RPM)              |
| `[21]`  | 1    | GPU temperature (°C)             |
| `[22]`  | 1    | RAM usage (%)                    |

Field-to-offset mapping was recovered by matching the order of the app's 11 `Q_INVOKABLE` setter
methods (`set_send_cpu_temperature`, `set_send_cpu_frequency`, ..., `set_send_ram_usage` — found as
plain strings in the binary, part of Qt's `moc`-generated metadata) against the order of `case`
labels in the corresponding `qt_metacall` dispatch function. Both lists have exactly 11 entries in
the same order, which is what makes the mapping unambiguous.

### Obfuscation

After building the 23-byte frame, bytes `[2:23]` (everything except the magic byte and the
connected flag) are each XORed with the constant **`0x02`**. This is not real encryption — the
original code has a separate code path for a 32-byte repeating XOR key that would apply to payloads
of 64 bytes or larger, but our 23-byte frame never reaches that size, so it always takes the
simpler, single-byte-constant path.

```python
def obfuscate(frame: bytes) -> bytes:
    return frame[:2] + bytes(b ^ 0x02 for b in frame[2:])
```

This transform is symmetric — applying it a second time on the device side (or in a test script)
recovers the original bytes.

### Transport

- Device: the `/dev/ttyACM*` (or `COMx` on Windows) exposed by the chip.
- Settings: 1,000,000 baud, 8 data bits, no parity, 1 stop bit, no flow control.
- Write the 23 obfuscated bytes directly — no framing, no read required. The device does not appear
  to send a reply over the serial port for this frame type (tested: nothing arrives on the read side
  after writing).
- Sending stops → display goes blank after a short delay. This matches the app's own connect/
  disconnect signal handling and appears to be intentional firmware behavior (stop hearing from the
  host, stop showing stale data), not a bug.

## What wasn't reverse-engineered

- **Pump fan speed / RPM display**, if the hardware supports showing it — the frame has fan-speed
  fields (`cpu_fan`, `gpu_fan`) but this driver always sends `0` for those (no fan RPM source was
  wired up; feel free to send a PR if you have a use for it). Note this is unrelated to the pump's
  own physical fan curve, which is controlled independently in hardware and not affected by this
  display protocol either way.
- Any **handshake/initialization sequence** beyond opening the serial port with the settings above.
  The original app has some retry/settle logic after first detecting the device (skips a few update
  cycles right after connecting), which appears to be a safety margin rather than a required
  handshake — this driver sends the first frame immediately and it has worked reliably in testing.
- The **HID interface** (`/dev/hidraw*`) that the device also exposes. Unused by this driver.

## Credits

The `relf108/idcooling-temp-display-linux` project (reverse-engineering a sibling product using the
same WCH chip family) was a useful early reference, even though that product's exact command
dialect turned out to be different from this one.
