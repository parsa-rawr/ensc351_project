#!/usr/bin/env python3
"""Publish CircuitCheck controller states on isolated MCU GPIO0 lines."""
import argparse
from contextlib import ExitStack
from enum import IntEnum
import json
import mmap
import os
from pathlib import Path
import signal
import socket
import struct
import sys
import time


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
    RED_5 = 18
    GREEN_5 = 19
    BLUE_5 = 20


MANUAL = {state.name.lower(): state for state in
          (State.OFF, State.RED, State.GREEN, State.BLUE, State.AMBER,
           State.PURPLE, State.WHITE, State.ANIMATION)}
IDENTIFY = (State.RED, State.GREEN, State.BLUE, State.WHITE, State.ANIMATION)
PRIMARY_TEST = (State.RED_5, State.GREEN_5, State.BLUE_5)
PRIMARY_HOLD_SECONDS = 5
INTERVAL = 0.2
STARTUP_SECONDS = 3
RESULT_SECONDS = 5
TERMINAL_PHASES = ("ABORTED", "COMPLETED", "FAILED")
WIRE_STEP = 0.005
GPIO_PLATFORM = "4201000.gpio"
GPIO_DEVICES = Path("/sys/bus/gpio/devices")
PINMUX_OWNERS = Path("/sys/kernel/debug/pinctrl/4084000.pinctrl-pinctrl-single/pinmux-pins")
GPIO_DIRECTION = 0x04201010
PIXEL_MASK = 1 << 7
DATA_GPIO, CLOCK_GPIO = 15, 16
GPIO_PADS = {DATA_GPIO: 0x0408403C, CLOCK_GPIO: 0x04084040}
GPIO_MASK = (1 << DATA_GPIO) | (1 << CLOCK_GPIO)
PAD_DEFAULT = 0x00050007
PAD_TX_DISABLE = 1 << 21
PAD_BOOT_ISOLATED = 0x08214007


def cleanup_confirmed(cleanup):
    return cleanup.get("board2") == cleanup.get("board3") == "confirmed"


def interpret(status):
    phase = status["state"]
    connections = [status[f"board{i}_connected"] for i in (2, 3)]
    if any(type(connected) is not bool for connected in connections):
        raise ValueError("invalid station connectivity")
    cleanup = status.get("cleanup_acknowledgements") or {}
    if (any(cleanup.get(f"board{i}") == "unconfirmed" for i in (2, 3))
            or (phase in TERMINAL_PHASES and not cleanup_confirmed(cleanup))):
        return State.ERROR
    if not all(connections):
        return State.DISCONNECTED
    if phase == "FAILED":
        return State.ERROR
    if phase in ("PREPARING", "ARMING"):
        return State.PREPARING
    if phase == "RUNNING":
        return State.RUNNING
    if phase == "IDLE":
        return State.READY
    if phase == "ABORTED":
        return State.ABORTED
    if phase == "COMPLETED":
        result = (status.get("measurement_result") or {}).get("status")
        if result in ("PASS", "FAIL"):
            return State.PASS if result == "PASS" else State.FAIL
        return State.ERROR
    raise ValueError("unknown controller state")


class StatusDisplay:
    def __init__(self):
        self.initialized = False
        self.terminal = None
        self.result_until = 0

    def select(self, status, now):
        state = interpret(status)
        was_initialized = self.initialized
        self.initialized = True
        phase = status["state"]
        if phase not in TERMINAL_PHASES:
            self.terminal = None
            return state
        if not cleanup_confirmed(status.get("cleanup_acknowledgements") or {}):
            return state

        terminal = (status.get("current_test_id"), phase)
        if terminal != self.terminal:
            self.terminal = terminal
            # A terminal result already present at startup is history.
            self.result_until = now + RESULT_SECONDS if was_initialized else now
        if state == State.DISCONNECTED or now < self.result_until:
            return state
        if phase == "COMPLETED" and state == State.ERROR:
            return state
        return State.READY


def controller_status():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
        connection.settimeout(0.12)
        connection.connect(("127.0.0.1", 35100))
        connection.send(b"STATUS")
        return json.loads(connection.recv(65535))


def read_state(display):
    try:
        return display.select(controller_status(), time.monotonic())
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return State.ERROR


def manual_state(command, elapsed, duration):
    if command == "primaries-5":
        return PRIMARY_TEST[min(int(elapsed / PRIMARY_HOLD_SECONDS), len(PRIMARY_TEST) - 1)]
    if command == "identify":
        return IDENTIFY[min(int(elapsed * len(IDENTIFY) / duration), len(IDENTIFY) - 1)]
    return MANUAL[command]


def find_gpio_chip(path):
    requested = Path(path).resolve() if path else None
    matches = [Path("/dev", candidate.name) for candidate in GPIO_DEVICES.glob("gpiochip*")
               if GPIO_PLATFORM in candidate.resolve().parts]
    if len(matches) != 1 or (requested is not None and requested != matches[0]):
        raise RuntimeError(f"cannot identify the requested MCU GPIO chip at {GPIO_PLATFORM}")
    return str(matches[0])


def map_page(fd, address, access):
    return mmap.mmap(fd, mmap.PAGESIZE, access=access,
                     offset=address - address % mmap.PAGESIZE)


def read_register(page, address):
    return struct.unpack_from("<I", page, address % mmap.PAGESIZE)[0]


def write_register(page, address, value):
    struct.pack_into("<I", page, address % mmap.PAGESIZE, value)


def restore_pad(line, offset, gpio, pads, address, original, claimed):
    line.set_direction_input()
    if not read_register(gpio, GPIO_DIRECTION) & (1 << offset):
        raise RuntimeError(f"GPIO{offset} did not return to input")
    current = read_register(pads, address)
    if current not in (original, claimed, claimed | PAD_TX_DISABLE):
        raise RuntimeError(f"GPIO{offset} pad changed while it was in use")
    if current != original:
        write_register(pads, address, original)
        if read_register(pads, address) != original:
            raise RuntimeError(f"GPIO{offset} pad could not be restored")


class GpioPublisher:
    def __init__(self, chip_path=None):
        import gpiod

        with ExitStack() as resources:
            chip = gpiod.Chip(find_gpio_chip(chip_path))
            resources.callback(chip.close)
            owners = PINMUX_OWNERS.read_text().splitlines()
            lines = {offset: chip.get_line(offset) for offset in GPIO_PADS}
            for offset, line in lines.items():
                owner = f"pin {offset} (PIN{offset}): (MUX UNCLAIMED) (GPIO UNCLAIMED)"
                if owner not in owners or line.is_used():
                    raise RuntimeError(f"MCU GPIO{offset} is claimed")

            fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
            resources.callback(os.close, fd)
            gpio = resources.enter_context(map_page(fd, GPIO_DIRECTION, mmap.ACCESS_READ))
            pads = resources.enter_context(map_page(fd, GPIO_PADS[DATA_GPIO], mmap.ACCESS_WRITE))
            deadline = time.monotonic() + 2
            while read_register(gpio, GPIO_DIRECTION) & PIXEL_MASK:
                if time.monotonic() >= deadline:
                    raise RuntimeError("R5 has not initialized the NeoPixel output")
                time.sleep(0.025)
            if read_register(gpio, GPIO_DIRECTION) & GPIO_MASK != GPIO_MASK:
                raise RuntimeError("MCU GPIO15 and GPIO16 must already be inputs")

            for offset, line in lines.items():
                address = GPIO_PADS[offset]
                original = read_register(pads, address)
                if original not in (PAD_DEFAULT, PAD_BOOT_ISOLATED):
                    raise RuntimeError(f"unexpected pad configuration for MCU GPIO{offset}: {original:#010x}")
                line.request(consumer="circuitcheck-neopixel", type=gpiod.LINE_REQ_DIR_IN)
                resources.callback(line.release)
                claimed = read_register(pads, address)
                if claimed != PAD_DEFAULT:
                    raise RuntimeError(f"GPIO{offset} pad changed on request")
                resources.callback(restore_pad, line, offset, gpio, pads, address, original, claimed)
                write_register(pads, address, claimed | PAD_TX_DISABLE)
                if read_register(pads, address) != claimed | PAD_TX_DISABLE:
                    raise RuntimeError(f"GPIO{offset} transmitter is not disabled")

            if read_register(gpio, GPIO_DIRECTION) & GPIO_MASK != GPIO_MASK:
                raise RuntimeError("MCU GPIO15 and GPIO16 did not remain inputs")
            self.data, self.clock = lines[DATA_GPIO], lines[CLOCK_GPIO]
            self.clock.set_direction_output(0)
            self.data.set_direction_output(1)
            if read_register(gpio, GPIO_DIRECTION) & GPIO_MASK:
                raise RuntimeError("GPIO publisher lines did not become outputs")
            if any(read_register(pads, address) != PAD_DEFAULT | PAD_TX_DISABLE
                   for address in GPIO_PADS.values()):
                raise RuntimeError("GPIO transmitter isolation changed on output request")
            self._set(self.clock, 1)
            self.resources = resources.pop_all()

    @staticmethod
    def _set(line, value):
        line.set_value(value)
        time.sleep(WIRE_STEP)

    def send(self, state):
        value = int(State(state))
        complement = value ^ 0x1F
        frame = (value << 6) | (complement << 1)
        # The receiver reads the internal DATAOUT latches. A complete frame
        # ends with a zero bit, commits one state and refreshes its heartbeat.
        self._set(self.data, 0)
        for shift in range(10, -1, -1):
            self._set(self.clock, 0)
            self._set(self.data, (frame >> shift) & 1)
            self._set(self.clock, 1)
        self._set(self.data, 1)

    def close(self):
        try:
            self._set(self.clock, 0)
            self._set(self.data, 1)
            self._set(self.clock, 1)
            self.send(State.OFF)
        finally:
            self.resources.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpiochip", help="override the detected MCU GPIO chip")
    parser.add_argument("--manual", choices=(*MANUAL, "identify", "primaries-5"))
    parser.add_argument("--seconds", type=float, default=5,
                        help="manual hold time, 1..30")
    args = parser.parse_args()
    if not 1 <= args.seconds <= 30:
        parser.error("--seconds must be between 1 and 30")
    duration = len(PRIMARY_TEST) * PRIMARY_HOLD_SECONDS if args.manual == "primaries-5" else args.seconds

    stop = False

    def finish(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    try:
        output = GpioPublisher(args.gpiochip)
        start = time.monotonic()
        previous = None
        display = StatusDisplay()
        try:
            while not stop:
                elapsed = time.monotonic() - start
                if args.manual:
                    if elapsed >= duration:
                        break
                    state = manual_state(args.manual, elapsed, duration)
                else:
                    state = State.STARTUP if elapsed < STARTUP_SECONDS else read_state(display)
                output.send(state)
                if state != previous:
                    print(f"NeoPixel: {state.name}", flush=True)
                    previous = state
                delay = INTERVAL
                if args.manual == "primaries-5":
                    next_color_at = (int(elapsed / PRIMARY_HOLD_SECONDS) + 1) * PRIMARY_HOLD_SECONDS
                    delay = min(delay, max(0, start + next_color_at - time.monotonic()))
                time.sleep(delay)
        finally:
            output.close()
    except (OSError, RuntimeError, ImportError) as error:
        print(f"NeoPixel GPIO publisher failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
