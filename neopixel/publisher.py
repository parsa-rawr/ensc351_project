#!/usr/bin/env python3
"""Publish CircuitCheck controller states on spare MCU GPIO0 lines."""
import argparse
from enum import IntEnum
import json
import signal
import socket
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


MANUAL = {state.name.lower(): state for state in
          (State.OFF, State.RED, State.GREEN, State.BLUE, State.AMBER,
           State.PURPLE, State.WHITE, State.ANIMATION)}
IDENTIFY = (State.RED, State.GREEN, State.BLUE, State.WHITE, State.ANIMATION)
INTERVAL = 0.2
STARTUP_SECONDS = 3
GPIO_CHIP = "/dev/gpiochip0"
# Bits 0..4 encode State; bit 5 toggles as a heartbeat. These lines are
# unused on Board 1 and are read from the MCU GPIO0 DATAOUT register by R5.
GPIO_LINES = (1, 10, 11, 12, 15, 16)


def interpret(status, initial):
    phase = status["state"]
    connections = [status[f"board{i}_connected"] for i in (2, 3)]
    if any(type(connected) is not bool for connected in connections):
        raise ValueError("invalid station connectivity")
    # A missing board always overrides a previous terminal result.
    if not all(connections):
        return State.STARTUP if initial and phase == "IDLE" else State.DISCONNECTED
    cleanup = status.get("cleanup_acknowledgements") or {}
    if phase == "FAILED" or any(cleanup.get(f"board{i}") == "unconfirmed"
                                  for i in (2, 3)):
        return State.ERROR
    if phase in ("PREPARING", "ARMING"):
        return State.PREPARING
    if phase == "RUNNING":
        return State.RUNNING
    if phase == "IDLE":
        return State.READY
    if phase == "ABORTED":
        return State.ABORTED if all(cleanup.get(f"board{i}") == "confirmed"
                                    for i in (2, 3)) else State.ERROR
    if phase == "COMPLETED":
        result = (status.get("measurement_result") or {}).get("status")
        confirmed = all(cleanup.get(f"board{i}") == "confirmed" for i in (2, 3))
        if confirmed and result in ("PASS", "FAIL"):
            return State.PASS if result == "PASS" else State.FAIL
        return State.ERROR
    raise ValueError("unknown controller state")


def controller_status():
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
        return State.ERROR, 0, False


def manual_state(command, elapsed, duration):
    if command == "identify":
        return IDENTIFY[min(int(elapsed * len(IDENTIFY) / duration), len(IDENTIFY) - 1)]
    return MANUAL[command]


class GpioPublisher:
    def __init__(self, chip_path=GPIO_CHIP):
        import gpiod

        self.chip = gpiod.Chip(chip_path)
        self.lines = self.chip.get_lines(GPIO_LINES)
        self.lines.request(consumer="circuitcheck-neopixel",
                           type=gpiod.LINE_REQ_DIR_OUT, default_vals=[0] * 6)
        self.heartbeat = 0

    def send(self, state):
        value = int(state)
        self.heartbeat ^= 1
        self.lines.set_values([(value >> bit) & 1 for bit in range(5)] +
                              [self.heartbeat])
        return True

    def close(self):
        try:
            self.send(State.OFF)
            time.sleep(0.05)
        finally:
            self.lines.release()
            self.chip.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpiochip", default=GPIO_CHIP)
    parser.add_argument("--manual", choices=(*MANUAL, "identify"))
    parser.add_argument("--seconds", type=float, default=5,
                        help="manual hold time, 1..30")
    args = parser.parse_args()
    if not 1 <= args.seconds <= 30:
        parser.error("--seconds must be between 1 and 30")

    try:
        output = GpioPublisher(args.gpiochip)
    except (OSError, ImportError) as error:
        print(f"NeoPixel GPIO setup failed: {error}", file=sys.stderr)
        return 2

    stop = False

    def finish(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    start = time.monotonic()
    seen_ready = False
    previous = None
    previous_test = None
    animation_start = 0
    try:
        while not stop:
            elapsed = time.monotonic() - start
            if args.manual:
                if elapsed >= args.seconds:
                    break
                state = manual_state(args.manual, elapsed, args.seconds)
                test = 0
            else:
                state, test, connected = read_state(
                    not seen_ready and elapsed < STARTUP_SECONDS)
                seen_ready |= connected
            if state != previous or test != previous_test:
                previous, previous_test = state, test
                animation_start = int(elapsed * 1000)
            output.send(state)
            time.sleep(INTERVAL)
    finally:
        output.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
