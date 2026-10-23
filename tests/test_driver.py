"""
Unit tests for the protocol/frame-building logic and the stateful sensor
reader. These don't need real hardware or a real GPU/CPU sensor -- they
test pure functions and isolated state, which is exactly what should be
covered without needing the actual pump display plugged in.

Run with: python3 -m pytest tests/
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pichau_display_driver import (  # noqa: E402
    FRAME_LEN, XOR_KEY, _clamp, build_frame, SensorReader,
    RawSerialPort, _open_serial, find_serial_port,
)


# --------------------------------------------------------------------------
# _clamp
# --------------------------------------------------------------------------

def test_clamp_within_range():
    assert _clamp(50, 0, 100) == 50


def test_clamp_below_range():
    assert _clamp(-10, 0, 255) == 0


def test_clamp_above_range():
    assert _clamp(300, 0, 255) == 255


def test_clamp_at_boundaries():
    assert _clamp(0, 0, 255) == 0
    assert _clamp(255, 0, 255) == 255


def test_clamp_casts_to_int():
    # sensor reads are sometimes floats (e.g. from parsing "42.0")
    assert _clamp(42.9, 0, 255) == 42


# --------------------------------------------------------------------------
# build_frame -- structure
# --------------------------------------------------------------------------

def _default_frame(**overrides):
    values = dict(
        cpu_temp=42, cpu_fan=1200, cpu_util=10, cpu_freq=4200,
        gpu_util=5, gpu_freq=1800, gpu_vram_used=1024, gpu_vram_total=16311,
        gpu_fan=1400, gpu_temp=55, ram_usage=25,
    )
    values.update(overrides)
    return build_frame(**values)


def test_frame_length_is_always_23_bytes():
    assert len(_default_frame()) == FRAME_LEN == 23


def test_frame_starts_with_magic_byte():
    frame = _default_frame()
    assert frame[0] == 0x74


def test_frame_first_two_bytes_are_not_xored():
    # bytes[0:2] are the magic byte and the "connected" flag -- the protocol
    # only obfuscates bytes[2:] (see docs/PROTOCOL.md)
    frame_connected = _default_frame(connected=True)
    frame_disconnected = _default_frame(connected=False)
    assert frame_connected[0] == frame_disconnected[0] == 0x74
    assert frame_connected[1] == 1
    assert frame_disconnected[1] == 0


def test_cpu_temp_byte_matches_hardware_validated_reference():
    # Regression test pinned to values that were confirmed live on real
    # hardware (see docs/PROTOCOL.md / project history): sending cpu_temp=77
    # made the physical display show "77", and cpu_temp=33 showed "33".
    frame_77 = _default_frame(cpu_temp=77)
    frame_33 = _default_frame(cpu_temp=33)
    assert frame_77[2] == 77 ^ XOR_KEY
    assert frame_33[2] == 33 ^ XOR_KEY


def test_gpu_temp_byte_is_at_offset_21():
    frame = _default_frame(gpu_temp=55)
    assert frame[21] == 55 ^ XOR_KEY


def test_ram_usage_byte_is_at_offset_22():
    frame = _default_frame(ram_usage=25)
    assert frame[22] == 25 ^ XOR_KEY


def test_xor_obfuscation_is_symmetric():
    # De-obfuscating (XORing again) bytes[2:] should recover the original,
    # pre-obfuscation values -- this is the same transform the device's
    # firmware presumably reverses on its end.
    frame = _default_frame(cpu_temp=42, gpu_temp=55, ram_usage=25)
    deobfuscated = frame[:2] + bytes(b ^ XOR_KEY for b in frame[2:])
    assert deobfuscated[2] == 42
    assert deobfuscated[21] == 55
    assert deobfuscated[22] == 25


# --------------------------------------------------------------------------
# build_frame -- clamping of out-of-range sensor values
# --------------------------------------------------------------------------

def test_negative_cpu_temp_is_clamped_not_wrapped():
    # Before the clamp was added, cpu_temp=-10 would wrap around via the
    # unsigned mask (-10 & 0xFF == 246) instead of failing safely to 0.
    frame = _default_frame(cpu_temp=-10)
    assert frame[2] == 0 ^ XOR_KEY


def test_out_of_range_high_cpu_temp_is_clamped():
    frame = _default_frame(cpu_temp=9001)
    assert frame[2] == 0xFF ^ XOR_KEY


def test_utilization_percentages_are_clamped_to_100():
    frame = _default_frame(cpu_util=150, gpu_util=999)
    assert frame[5] == 100 ^ XOR_KEY  # cpu_util
    assert frame[8] == 100 ^ XOR_KEY  # gpu_util


def test_build_frame_never_raises_on_wild_input():
    # A flaky sensor could hand us almost anything; build_frame should
    # always come back with a valid 23-byte frame rather than raising.
    frame = _default_frame(
        cpu_temp=-999999, cpu_fan=-1, cpu_util=-50, cpu_freq=10**9,
        gpu_util=10**9, gpu_freq=-1, gpu_vram_used=-1, gpu_vram_total=10**12,
        gpu_fan=-1, gpu_temp=10**9, ram_usage=-1,
    )
    assert len(frame) == FRAME_LEN


# --------------------------------------------------------------------------
# SensorReader -- state isolation and GPU caching
# --------------------------------------------------------------------------

def test_cpu_util_first_call_returns_zero_baseline():
    reader = SensorReader()
    # first call has no previous /proc/stat sample to diff against
    assert reader.read_cpu_util_percent() == 0


def test_sensor_reader_instances_do_not_share_state():
    a = SensorReader()
    b = SensorReader()
    a.read_cpu_util_percent()
    assert a._cpu_util_prev is not None
    assert b._cpu_util_prev is None


def test_gpu_stats_are_cached_within_the_cache_window():
    reader = SensorReader(gpu_cache_seconds=10)
    calls = {"n": 0}

    def fake_read():
        calls["n"] += 1
        return {"gpu_temp": calls["n"], "gpu_util": 0, "gpu_freq": 0,
                "gpu_vram_used": 0, "gpu_vram_total": 0, "gpu_fan": 0}

    reader._read_gpu_uncached = fake_read

    first = reader.read_gpu_stats(now=0.0)
    second = reader.read_gpu_stats(now=1.0)  # well within the 10s window

    assert calls["n"] == 1
    assert first == second


def test_gpu_stats_are_refreshed_after_the_cache_window():
    reader = SensorReader(gpu_cache_seconds=2)
    calls = {"n": 0}

    def fake_read():
        calls["n"] += 1
        return {"gpu_temp": calls["n"], "gpu_util": 0, "gpu_freq": 0,
                "gpu_vram_used": 0, "gpu_vram_total": 0, "gpu_fan": 0}

    reader._read_gpu_uncached = fake_read

    reader.read_gpu_stats(now=0.0)
    reader.read_gpu_stats(now=100.0)  # long past the 2s window

    assert calls["n"] == 2


# --------------------------------------------------------------------------
# Serial engine and fallback tests
# --------------------------------------------------------------------------

def test_raw_serial_port_pty_roundtrip():
    import pty
    master, slave = pty.openpty()
    try:
        slave_name = os.ttyname(slave)
        with RawSerialPort(slave_name, baudrate=1000000) as ser:
            payload = b"\x74\x01\x28\x06"
            n = ser.write(payload)
            ser.flush()
            assert n == len(payload)
            received = os.read(master, 1024)
            assert received == payload
    finally:
        os.close(master)
        os.close(slave)


def test_open_serial_falls_back_to_raw_serial_port():
    import pty
    master, slave = pty.openpty()
    try:
        slave_name = os.ttyname(slave)
        ser = _open_serial(None, slave_name)
        assert isinstance(ser, RawSerialPort)
        ser.close()
    finally:
        os.close(master)
        os.close(slave)


def test_find_serial_port_returns_string_or_none():
    res = find_serial_port()
    assert res is None or isinstance(res, str)

