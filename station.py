#!/usr/bin/env python3
"""CircuitCheck Pro Board 3 UDP station with simulated stimulus outputs."""

import argparse
import ipaddress
import math
import re
import selectors
import signal
import socket
import time
from dataclasses import dataclass


BOARD1_PORT = 35101
BOARD3_PORT = 35103
RC_PHASE_SECONDS = 3
TEST_ID = re.compile(r"[A-Za-z0-9_.-]{1,79}")
FAULTS_BY_TEST = {
    "DIVIDER": {"NONE", "WRONG_VALUE", "NO_SIGNAL"},
    "RC": {"NONE", "WRONG_VALUE", "NO_SIGNAL"},
    "PWM": {"NONE", "WRONG_FREQ", "NO_SIGNAL"},
}


@dataclass
class Test:
    test_id: str
    test_type: str
    fault: str
    started_at: float | None = None
    phase: str | None = None


class Station:
    def __init__(self, max_stimulus_seconds):
        self.max_stimulus_seconds = max_stimulus_seconds
        self.active = None
        self.retired = set()

    @staticmethod
    def log(message):
        print(f"SIMULATED Board 3: {message}", flush=True)

    def stop(self, reason):
        if self.active is None:
            return
        self.log(f"{self.active.test_id}: safe idle, outputs released ({reason})")
        self.retired.add(self.active.test_id)
        self.active = None

    def update(self, now):
        """Apply due transitions and return the next monotonic deadline."""
        test = self.active
        if test is None or test.started_at is None:
            return None
        expiry = test.started_at + self.max_stimulus_seconds
        if now >= expiry:
            self.stop("local stimulus timeout")
            return None
        if test.test_type != "RC" or test.fault == "NO_SIGNAL":
            return expiry

        discharge = test.started_at + RC_PHASE_SECONDS
        finish = discharge + RC_PHASE_SECONDS
        if now >= finish:
            self.stop("RC sequence complete")
            return None
        if now >= discharge:
            if test.phase != "discharge":
                test.phase = "discharge"
                self.log(f"{test.test_id}: RC discharging")
            return min(finish, expiry)
        return min(discharge, expiry)

    def prepare(self, test_id, test_type, fault):
        if fault not in FAULTS_BY_TEST.get(test_type, ()):
            return f"ERROR,{test_id},invalid_type_or_fault"
        if test_id in self.retired:
            return f"ERROR,{test_id},test_already_ended"
        if self.active is not None:
            if self.active.test_id != test_id:
                return f"ERROR,{test_id},station_busy"
            if (self.active.test_type, self.active.fault) != (test_type, fault):
                return f"ERROR,{test_id},conflicting_prepare"
        else:
            if test_type == "RC":
                self.log(f"{test_id}: RC preconditioned, baseline 0.00 V")
            self.active = Test(test_id, test_type, fault)
            self.log(f"{test_id}: prepared {test_type} with fault {fault}")
        return f"ACK,{test_id},PREPARE"

    def start(self, test_id, test_type, now):
        test = self.active
        if test is None or test.test_id != test_id:
            reason = "test_already_ended" if test_id in self.retired else "not_prepared"
            return f"ERROR,{test_id},{reason}"
        if test.test_type != test_type:
            return f"ERROR,{test_id},conflicting_start"
        if test.started_at is None:
            test.started_at = now
            if test.fault == "NO_SIGNAL":
                self.log(f"{test_id}: emitter disabled")
            elif test_type == "RC":
                test.phase = "charge"
                resistance = 10000 if test.fault == "WRONG_VALUE" else 50000
                self.log(f"{test_id}: RC charging through {resistance} ohms")
            elif test_type == "PWM":
                frequency = 10 if test.fault == "WRONG_FREQ" else 20
                self.log(f"{test_id}: PWM at {frequency} Hz")
            else:
                top = 20000 if test.fault == "WRONG_VALUE" else 10000
                self.log(f"{test_id}: 3.3 V divider, {top} ohms top, 10000 ohms bottom")
        return f"ACK,{test_id},START"

    def receive(self, packet, now):
        try:
            fields = packet.decode("utf-8").split(",")
        except UnicodeDecodeError:
            return None
        command = fields[0]
        if any("\r" in field or "\n" in field for field in fields):
            return None
        if command == "PING" and len(fields) == 2 and fields[1]:
            return f"PONG,3,{fields[1]}"
        field_counts = {"PREPARE": 4, "START": 3, "ABORT": 2}
        if field_counts.get(command) != len(fields) or not TEST_ID.fullmatch(fields[1]):
            return None
        test_id = fields[1]
        if command == "PREPARE":
            return self.prepare(test_id, fields[2], fields[3])
        if command == "START":
            return self.start(test_id, fields[2], now)
        if self.active is not None and self.active.test_id == test_id:
            self.stop("ABORT")
        self.retired.add(test_id)
        return f"ACK,{test_id},ABORT"


def serve(board1_ip, bind_ip, max_stimulus_seconds):
    station = Station(max_stimulus_seconds)
    controller = (board1_ip, BOARD1_PORT)
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp, selectors.DefaultSelector() as selector:
        udp.bind((bind_ip, BOARD3_PORT))
        udp.setblocking(False)
        selector.register(udp, selectors.EVENT_READ)
        station.log(f"listening on {bind_ip}:{BOARD3_PORT}, controller {board1_ip}:{BOARD1_PORT}")
        try:
            while not stopping:
                now = time.monotonic()
                deadline = station.update(now)
                timeout = 0.1 if deadline is None else min(0.1, max(0, deadline - now))
                if not selector.select(timeout) or stopping:
                    continue
                try:
                    packet, source = udp.recvfrom(65535)
                except BlockingIOError:
                    continue
                now = time.monotonic()
                station.update(now)
                if source != controller:
                    continue
                reply = station.receive(packet, now)
                if reply is not None:
                    try:
                        udp.sendto(reply.encode("utf-8"), source)
                    except OSError as exc:
                        station.log(f"could not send UDP reply: {exc}")
        finally:
            station.stop("station exiting")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board1-ip", type=ipaddress.IPv4Address, default="127.0.0.1")
    parser.add_argument("--bind-ip", type=ipaddress.IPv4Address, default="0.0.0.0")
    parser.add_argument("--max-stimulus-seconds", type=float, default=8)
    args = parser.parse_args()
    if not math.isfinite(args.max_stimulus_seconds) or args.max_stimulus_seconds <= 0:
        parser.error("--max-stimulus-seconds must be finite and positive")
    serve(str(args.board1_ip), str(args.bind_ip), args.max_stimulus_seconds)


if __name__ == "__main__":
    main()
