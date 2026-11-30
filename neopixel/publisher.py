#!/usr/bin/env python3
"""Publish Board 1 status to the verified MCU R5 RPMsg character endpoint."""
import argparse
from enum import IntEnum
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import stat
import struct
import sys
import time
import zlib


class State(IntEnum):
    OFF = 0
    STARTUP = 1
    READY = 2
    PREPARING = 3
    RUNNING = 4
    PASS = 5
    FAIL = 6
    DISCONNECTED = 7
    ABORTED = 8
    ERROR = 9
    STALE = 10
    RED = 11
    GREEN = 12
    BLUE = 13
    AMBER = 14
    PURPLE = 15
    WHITE = 16
    ANIMATION = 17


MANUAL = {state.name.lower(): state for state in (State.OFF, State.RED, State.GREEN,
          State.BLUE, State.AMBER, State.PURPLE, State.WHITE, State.ANIMATION)}
IDENTIFY = (State.RED, State.GREEN, State.BLUE, State.WHITE, State.ANIMATION)
INTERVAL = 0.2
STARTUP_SECONDS = 3
CHANNEL = "rpmsg_chrdev"


def interpret(status, initial):
    phase = status["state"]
    connections = [status[f"board{i}_connected"] for i in (2, 3)]
    if any(type(connected) is not bool for connected in connections):
        raise ValueError("invalid station connectivity")
    cleanup = status.get("cleanup_acknowledgements") or {}
    confirmed = all(cleanup.get(f"board{i}") == "confirmed" for i in (2, 3))
    if phase == "FAILED" or "unconfirmed" in cleanup.values():
        return State.ERROR
    if not all(connections):
        return State.STARTUP if initial and phase == "IDLE" else State.DISCONNECTED
    if phase in ("PREPARING", "ARMING"):
        return State.PREPARING
    if phase == "RUNNING":
        return State.RUNNING
    if phase == "IDLE":
        return State.READY
    if phase == "ABORTED":
        return State.ABORTED if confirmed else State.ERROR
    if phase == "COMPLETED":
        result = (status.get("measurement_result") or {}).get("status")
        if confirmed and result in ("PASS", "FAIL"):
            return State.PASS if result == "PASS" else State.FAIL
        return State.ERROR
    raise ValueError("unknown controller state")


def controller_status():
    # A new source port prevents a delayed reply to a previous poll being reused.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
        connection.settimeout(0.12)
        connection.connect(("127.0.0.1", 35100))
        connection.send(b"STATUS")
        return json.loads(connection.recv(65535))


def read_state(booting):
    try:
        status = controller_status()
        state = interpret(status, booting)
        test = zlib.crc32(str(status.get("current_test_id") or "").encode())
        connected = status["board2_connected"] and status["board3_connected"]
        return state, test, connected
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return (State.STARTUP if booting else State.STALE), 0, False


def manual_state(command, elapsed, duration):
    if command == "identify":
        return IDENTIFY[min(int(elapsed * len(IDENTIFY) / duration), len(IDENTIFY) - 1)]
    return MANUAL[command]


def endpoint(core, sysfs=Path("/sys/class/rpmsg"), dev=Path("/dev")):
    matches = []
    for entry in sysfs.glob("rpmsg[0-9]*"):
        try:
            resolved = entry.resolve(strict=True)
            if core not in resolved.parts:
                continue
            channel = next((parent for parent in resolved.parents
                            if f".{CHANNEL}." in parent.name), None)
            if channel is None or (channel / "name").read_text().strip() != CHANNEL:
                continue
            device = dev / entry.name
            if stat.S_ISCHR(device.stat().st_mode):
                matches.append(device)
        except OSError:
            continue
    if len(matches) != 1:
        raise OSError(f"expected one {CHANNEL} endpoint on {core}; found {len(matches)}")
    return matches[0]


class Publisher:
    def __init__(self, core, brightness):
        self.core = core
        self.brightness = brightness
        self.session = secrets.randbelow(2**32 - 1) + 1
        self.sequence = 0
        self.fd = None
        self.last_error = None

    def send(self, state, test=0):
        try:
            if self.fd is None:
                self.fd = os.open(endpoint(self.core), os.O_WRONLY | os.O_NONBLOCK |
                                  os.O_CLOEXEC | os.O_NOFOLLOW)
            self.sequence = (self.sequence + 1) % 2**32
            data = struct.pack("<4sBBBBIII", b"CCNP", 1, state, self.brightness,
                               0, self.session, self.sequence, test)
            if os.write(self.fd, data) != len(data):
                raise OSError("incomplete RPMsg datagram")
            if self.last_error is not None:
                print("NeoPixel endpoint recovered", file=sys.stderr)
            self.last_error = None
            return True
        except OSError as error:
            if str(error) != self.last_error:
                print(f"NeoPixel unavailable: {error}", file=sys.stderr)
                self.last_error = str(error)
            self.close()
            return False

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", required=True)
    parser.add_argument("--brightness", type=int, choices=range(26), default=20,
                        metavar="0..25")
    parser.add_argument("--manual", choices=(*MANUAL, "identify"))
    parser.add_argument("--seconds", type=float, default=5, help="manual hold time, 1..30")
    args = parser.parse_args()
    if not 1 <= args.seconds <= 30:
        parser.error("--seconds must be between 1 and 30")
    if args.manual == "identify" and args.seconds < len(IDENTIFY):
        parser.error("identify needs at least 5 seconds")
    output = Publisher(args.core, args.brightness)
    stop = False

    def finish(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    start = time.monotonic()
    seen_ready = False
    sent = False
    previous_manual = None
    try:
        while not stop:
            elapsed = time.monotonic() - start
            test = 0
            if args.manual:
                if elapsed >= args.seconds:
                    break
                state = manual_state(args.manual, elapsed, args.seconds)
                if args.manual == "identify" and state != previous_manual:
                    print(f"Expected display: {state.name.lower()}", flush=True)
                    previous_manual = state
            else:
                state, test, connected = read_state(not seen_ready and elapsed < STARTUP_SECONDS)
                seen_ready |= connected
            ok = output.send(state, test)
            sent |= ok
            if args.manual and not ok:
                return 1
            time.sleep(INTERVAL)
    finally:
        if sent:
            output.send(State.OFF)
        output.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
