#!/usr/bin/env python3
"""Select only the verified MCU R5 and preserve its firmware selection."""
import os
from pathlib import Path
import struct
import sys
import time

CORE = "79000000.r5f"
FIRMWARE = "circuitcheck-neopixel-gpio-serial-pmu.elf"
RECORD = Path("/run/circuitcheck-neopixel/previous-firmware")
EXPECTED = [(0xA1000000, 0x100000), (0xA1100000, 0xF00000)]


def find_core(wait_seconds=0):
    deadline = time.monotonic() + wait_seconds
    while True:
        matches = [p for p in Path("/sys/class/remoteproc").glob("remoteproc[0-9]*")
                   if (p / "name").read_text().strip() == CORE]
        if len(matches) == 1:
            return matches[0]
        if matches or time.monotonic() >= deadline:
            raise RuntimeError(f"expected one remoteproc named {CORE}, found {len(matches)}")
        time.sleep(0.2)


def verify_reservation(core):
    node = core / "device/of_node"
    references = struct.unpack(">II", (node / "memory-region").read_bytes())
    root = Path("/sys/firmware/devicetree/base/reserved-memory")
    regions = {}
    for sub in root.iterdir():
        if (sub / "phandle").exists():
            handle, = struct.unpack(">I", (sub / "phandle").read_bytes())
            regions[handle] = sub
    actual = []
    for handle in references:
        region = regions[handle]
        if not (region / "no-map").exists():
            raise RuntimeError(f"{region.name} is not marked no-map")
        actual.append(struct.unpack(">QQ", (region / "reg").read_bytes()))
    if actual != EXPECTED:
        raise RuntimeError(f"reserved memory does not match firmware: {actual}")


def main(action):
    if action == "enabled":
        return 0 if os.environ.get("NEOPIXEL_ENABLED") == "1" else 1
    core = find_core(wait_seconds=5 if action == "start" else 0)
    verify_reservation(core)
    state = core / "state"
    firmware = core / "firmware"
    mode, current = state.read_text().strip(), firmware.read_text().strip()
    print(f"{CORE}: {core.name}, state={mode}, firmware={current}", flush=True)
    if action == "inspect":
        return 0
    if action == "stop":
        if not RECORD.exists():
            raise RuntimeError("no recorded firmware selection for this subsystem")
        previous = RECORD.read_text().strip()
        if current == FIRMWARE:
            if mode == "running":
                state.write_text("stop\n")
            elif mode != "offline":
                raise RuntimeError(f"cannot stop core in state {mode}")
            firmware.write_text(previous + "\n")
        elif mode != "offline" or current != previous:
            raise RuntimeError("MCU firmware has changed since activation")
        RECORD.unlink()
        return 0

    if mode == "running" and current == FIRMWARE and RECORD.exists():
        return 0
    if mode != "offline" or not current or not Path("/lib/firmware", FIRMWARE).is_file():
        raise RuntimeError("MCU is occupied or the dedicated firmware file is missing")
    RECORD.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    if not RECORD.exists():
        with RECORD.open("x") as old:
            old.write(current + "\n")
    try:
        firmware.write_text(FIRMWARE + "\n")
        state.write_text("start\n")
    except OSError:
        if state.read_text().strip() == "offline":
            firmware.write_text(RECORD.read_text())
            RECORD.unlink()
        raise
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("enabled", "inspect", "start", "stop"):
        sys.exit("usage: remoteproc.py enabled|inspect|start|stop")
    try:
        sys.exit(main(sys.argv[1]))
    except (RuntimeError, OSError, KeyError, struct.error) as error:
        sys.exit(f"NeoPixel remoteproc: {error}")
