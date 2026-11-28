#!/usr/bin/env python3
"""Run Board 3 protocol checks without a controller or Wi-Fi."""

import contextlib
import io
import select
import socket
import subprocess
import sys
import unittest
from pathlib import Path

from station import BOARD1_PORT, BOARD3_PORT, Station


class StationChecks(unittest.TestCase):
    def setUp(self):
        self.station = Station(8)
        self.output = io.StringIO()
        redirect = contextlib.redirect_stdout(self.output)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def command(self, packet, at=0):
        return self.station.receive(packet.encode("utf-8"), at)

    def test_rc_phases_and_retries(self):
        self.assertEqual(self.command("PREPARE,rc-1,RC,WRONG_VALUE"), "ACK,rc-1,PREPARE")
        self.assertIn("baseline 0.00 V", self.output.getvalue())
        self.assertEqual(self.command("START,rc-1,RC", at=1), "ACK,rc-1,START")
        self.assertEqual(self.command("START,rc-1,RC", at=3), "ACK,rc-1,START")
        self.assertEqual(self.station.update(3.9), 4)
        self.assertEqual(self.station.update(4), 7)
        self.assertEqual(self.station.active.phase, "discharge")
        self.assertIsNone(self.station.update(7))
        self.assertIsNone(self.station.active)
        self.assertEqual(self.command("ABORT,rc-1", at=7), "ACK,rc-1,ABORT")
        self.assertEqual(self.output.getvalue().count("RC charging through 10000 ohms"), 1)

    def test_pwm_fault_and_watchdog(self):
        self.assertEqual(self.command("PREPARE,pwm-1,PWM,WRONG_FREQ"), "ACK,pwm-1,PREPARE")
        self.assertEqual(self.command("START,pwm-1,PWM", at=1), "ACK,pwm-1,START")
        self.assertEqual(self.station.update(8.9), 9)
        self.assertIsNone(self.station.update(9))
        self.assertEqual(self.command("START,pwm-1,PWM", at=10), "ERROR,pwm-1,test_already_ended")
        self.assertIn("PWM at 10 Hz", self.output.getvalue())
        self.assertIn("safe idle, outputs released (local stimulus timeout)", self.output.getvalue())

    def test_divider_no_signal_and_idempotent_abort(self):
        self.assertEqual(self.command("PREPARE,div-1,DIVIDER,NO_SIGNAL"), "ACK,div-1,PREPARE")
        self.assertEqual(self.command("START,div-1,DIVIDER"), "ACK,div-1,START")
        self.assertIn("emitter disabled", self.output.getvalue())
        self.assertEqual(self.command("ABORT,other"), "ACK,other,ABORT")
        self.assertEqual(self.station.active.test_id, "div-1")
        self.assertEqual(self.command("ABORT,div-1"), "ACK,div-1,ABORT")
        self.assertEqual(self.command("ABORT,div-1"), "ACK,div-1,ABORT")
        self.assertEqual(self.output.getvalue().count("safe idle, outputs released (ABORT)"), 1)

    def test_heartbeat_and_invalid_fault(self):
        self.assertEqual(self.command("PING,offline-check"), "PONG,3,offline-check")
        self.assertIsNone(self.command("PING,offline-check\n"))
        self.assertEqual(
            self.command("PREPARE,wrong,RC,WRONG_FREQ"),
            "ERROR,wrong,invalid_type_or_fault",
        )
        self.assertIsNone(self.station.active)


class LoopbackChecks(unittest.TestCase):
    def test_heartbeat_uses_station_port(self):
        try:
            controller = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        except PermissionError as exc:
            self.skipTest(f"environment blocks UDP sockets: {exc}")
        with controller:
            controller.bind(("127.0.0.1", BOARD1_PORT))
            controller.settimeout(1)
            station_path = Path(__file__).with_name("station.py")
            with subprocess.Popen(
                [sys.executable, str(station_path), "--bind-ip", "127.0.0.1"],
                stdout=subprocess.PIPE,
                text=True,
            ) as process:
                try:
                    ready, _, _ = select.select([process.stdout], [], [], 3)
                    self.assertTrue(ready, "Board 3 did not report startup")
                    self.assertIn(f"listening on 127.0.0.1:{BOARD3_PORT}", process.stdout.readline())
                    controller.sendto(b"PING,offline-check", ("127.0.0.1", BOARD3_PORT))
                    reply, source = controller.recvfrom(256)
                    self.assertEqual(source, ("127.0.0.1", BOARD3_PORT))
                    self.assertEqual(reply, b"PONG,3,offline-check")
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
