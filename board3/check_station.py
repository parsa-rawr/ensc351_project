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
from unittest.mock import Mock, call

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

    def test_physical_pwm_edges_duplicates_and_abort(self):
        pwm, selector = Mock(), Mock()
        self.station = Station(8, pwm_hardware=pwm, fault_selector=selector)
        self.assertEqual(self.command("PREPARE,p,PWM,NONE"), "ACK,p,PREPARE")
        self.assertEqual(pwm.mock_calls, [call.acquire()])
        self.assertEqual(self.command("START,p,PWM", 1), "ACK,p,START")
        self.assertEqual(self.command("START,p,PWM", 1.01), "ACK,p,START")
        self.assertAlmostEqual(self.station.update(1.026), 1.05)
        self.assertAlmostEqual(self.station.update(1.051), 1.075)
        self.assertEqual(self.command("PING,live", 1.06), "PONG,3,live")
        self.command("ABORT,p", 1.07)
        self.command("ABORT,p", 1.08)
        self.assertEqual(pwm.mock_calls, [
            call.acquire(), call.drive(True), call.drive(False), call.drive(True), call.release(),
        ])
        selector.acquire.assert_not_called()
        selector.release.assert_not_called()

    def test_physical_pwm_wrong_frequency_and_late_wakeup(self):
        pwm = Mock()
        self.station = Station(8, pwm_hardware=pwm)
        self.command("PREPARE,p,PWM,WRONG_FREQ")
        self.command("START,p,PWM", 1)
        self.assertAlmostEqual(self.station.update(1.026), 1.05)
        self.assertAlmostEqual(self.station.update(1.051), 1.1)
        self.assertAlmostEqual(self.station.update(1.221), 1.25)
        self.assertEqual(pwm.mock_calls, [call.acquire(), call.drive(True), call.drive(False), call.drive(True)])
        self.station.update(9)
        pwm.release.assert_called_once()

    def test_physical_pwm_no_signal_and_prepared_expiry(self):
        pwm = Mock()
        self.station = Station(8, pwm_hardware=pwm)
        self.command("PREPARE,quiet,PWM,NO_SIGNAL")
        self.command("START,quiet,PWM", 1)
        self.assertEqual(self.station.update(2), 9)
        pwm.drive.assert_not_called()
        self.station.update(9)
        pwm.release.assert_called_once()
        self.command("PREPARE,unused,PWM,NONE", 10)
        self.station.update(18)
        self.assertEqual(pwm.release.call_count, 2)

    def test_physical_pwm_cleanup_failure_blocks_next_test(self):
        pwm = Mock()
        self.station = Station(8, pwm_hardware=pwm)
        self.command("PREPARE,p,PWM,NONE")
        self.command("START,p,PWM", 1)
        pwm.release.side_effect = OSError("release failed")
        with self.assertRaises(OSError):
            self.command("ABORT,p", 2)
        self.assertEqual(self.command("ABORT,p", 3), "ERROR,p,cleanup_unconfirmed")
        self.assertEqual(self.command("PREPARE,next,PWM,NONE", 4),
                         "ERROR,next,previous_cleanup_unconfirmed")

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

    def test_website_rc_requires_fresh_physical_baseline(self):
        hardware = Mock()
        self.station = Station(8, hardware, 0.10, relay_baseline=True)
        self.assertIsNone(self.command("PREPARE,rc-live,RC,NONE"))
        hardware.acquire.assert_called_once()
        self.assertEqual(self.station.rc_report, "RC_STATE,rc-live,baseline,-")
        first = self.station.baseline_probe(0).split(",")[-1]
        self.assertIsNone(self.command(f"RC_BASELINE,old-test,{first},22", 0.1))
        self.assertIsNone(self.command(f"RC_BASELINE,rc-live,{first},22", 0.41))
        second = self.station.baseline_probe(0.41).split(",")[-1]
        self.assertIsNone(self.command(f"RC_BASELINE,rc-live,{second},242", 0.5))
        self.assertEqual(self.station.rc_report, "RC_STATE,rc-live,baseline,242")
        self.assertEqual(self.command("START,rc-live,RC", 0.5), "ERROR,rc-live,baseline_not_verified")
        hardware.drive.assert_not_called()
        third = self.station.baseline_probe(0.7).split(",")[-1]
        self.assertEqual(self.command(f"RC_BASELINE,rc-live,{third},83", 0.8), "ACK,rc-live,PREPARE")
        self.assertEqual(self.station.rc_report, "RC_STATE,rc-live,ready,83")
        self.assertEqual(self.command("START,rc-live,RC", 1), "ACK,rc-live,START")
        hardware.drive.assert_called_once_with(True)
        self.assertEqual(self.station.rc_report, "RC_STATE,rc-live,charge,83")
        self.station.update(4)
        hardware.drive.assert_called_with(False)
        self.assertEqual(self.station.rc_report, "RC_STATE,rc-live,discharge,83")
        self.assertEqual(self.command("ABORT,rc-live", 5), "ACK,rc-live,ABORT")
        hardware.release.assert_called_once()
        self.assertEqual(self.station.rc_report, "RC_STATE,rc-live,safe_idle,83")

    def test_programmable_rc_uses_supply_after_fresh_low_baseline(self):
        gpio, supply = Mock(), Mock(owner=None, failed=False)
        self.station = Station(8, gpio, 0.10, relay_baseline=True,
                               supply=supply, supply_tests=("RC",))
        self.assertIsNone(self.command("PREPARE,rc-pwm,RC,NONE,V100"))
        supply.test_drive.assert_called_once_with(100, None)
        drive = supply.test_drive.return_value
        drive.acquire.assert_called_once()
        nonce = self.station.baseline_probe(0).split(",")[-1]
        self.assertEqual(self.command(f"RC_BASELINE,rc-pwm,{nonce},15", 0.1),
                         "ACK,rc-pwm,PREPARE")
        self.assertEqual(self.command("START,rc-pwm,RC", 0.2), "ACK,rc-pwm,START")
        drive.drive.assert_called_once_with(True)
        self.station.update(3.3)
        drive.drive.assert_called_with(False)
        self.assertEqual(self.command("ABORT,rc-pwm", 3.4), "ACK,rc-pwm,ABORT")
        drive.release.assert_called_once()
        self.assertEqual(gpio.mock_calls, [])

    def test_nominal_physical_divider_drives_its_gpio_until_abort(self):
        rc = Mock()
        divider = Mock()
        self.station = Station(8, hardware=rc, divider_hardware=divider)
        self.assertEqual(self.command("PREPARE,d1,DIVIDER,WRONG_VALUE"),
                         "ERROR,d1,unsupported_physical_configuration")
        self.assertEqual(self.command("START,d1,DIVIDER"), "ERROR,d1,not_prepared")
        self.assertEqual(self.command("PREPARE,d1,DIVIDER,NONE"), "ACK,d1,PREPARE")
        self.assertEqual(self.command("PREPARE,d1,DIVIDER,NONE"), "ACK,d1,PREPARE")
        self.assertEqual(divider.mock_calls, [call.acquire()])
        self.assertEqual(self.command("START,d1,DIVIDER", 1), "ACK,d1,START")
        self.assertEqual(self.command("START,d1,DIVIDER", 2), "ACK,d1,START")
        self.assertEqual(self.command("ABORT,d1", 3), "ACK,d1,ABORT")
        self.assertEqual(self.command("ABORT,d1", 4), "ACK,d1,ABORT")
        self.assertEqual(divider.mock_calls, [call.acquire(), call.drive(True), call.release()])
        self.assertEqual(rc.mock_calls, [])
        self.assertIsNone(self.station.rc_report)

    def test_nominal_physical_divider_watchdog_and_cleanup_failure(self):
        divider = Mock()
        self.station = Station(8, divider_hardware=divider)
        self.command("PREPARE,expires,DIVIDER,NONE")
        self.assertIsNone(self.station.update(8))
        self.assertEqual(divider.mock_calls, [call.acquire(), call.release()])
        self.command("PREPARE,timeout,DIVIDER,NONE", 10)
        self.command("START,timeout,DIVIDER", 11)
        self.assertEqual(self.station.update(18), 19)
        self.assertIsNone(self.station.update(19))
        self.assertEqual(divider.mock_calls[-3:], [call.acquire(), call.drive(True), call.release()])
        self.assertEqual(self.command("ABORT,timeout", 20), "ACK,timeout,ABORT")
        self.command("PREPARE,failure,DIVIDER,NONE", 21)
        self.command("START,failure,DIVIDER", 22)
        divider.release.side_effect = OSError("cannot release GPIO")
        with self.assertRaises(OSError):
            self.station.update(30)
        self.assertEqual(self.command("ABORT,failure", 31), "ERROR,failure,cleanup_unconfirmed")
        self.assertEqual(self.command("PREPARE,retry,DIVIDER,NONE", 31),
                         "ERROR,retry,previous_cleanup_unconfirmed")

    def test_shared_selector_switches_only_while_drive_is_low(self):
        wiring = Mock()
        wiring.rc.baseline_volts.return_value = 0.081
        self.station = Station(8, wiring.rc, 0.10, divider_hardware=wiring.divider,
                               fault_selector=wiring.selector)
        for kind, drive in (("RC", wiring.rc), ("DIVIDER", wiring.divider)):
            for fault in ("WRONG_VALUE", "NONE", "NO_SIGNAL"):
                with self.subTest(kind=kind, fault=fault):
                    test_id = f"{kind}-{fault}"
                    wiring.reset_mock()
                    self.assertEqual(self.command(f"PREPARE,{test_id},{kind},{fault}"),
                                     f"ACK,{test_id},PREPARE")
                    prefix = "rc" if kind == "RC" else "divider"
                    calls = [getattr(call, prefix).acquire(), call.selector.acquire()]
                    if fault == "WRONG_VALUE":
                        calls.append(call.selector.drive(True))
                    if kind == "RC":
                        calls.append(call.rc.baseline_volts())
                    self.assertEqual(wiring.mock_calls, calls)
                    self.assertEqual(self.command(f"PREPARE,{test_id},{kind},{fault}"),
                                     f"ACK,{test_id},PREPARE")
                    self.assertEqual(wiring.mock_calls, calls)
                    self.assertEqual(self.command(f"START,{test_id},{kind}", 1),
                                     f"ACK,{test_id},START")
                    if fault == "NO_SIGNAL":
                        drive.drive.assert_not_called()
                        drive.release.assert_not_called()
                    else:
                        drive.drive.assert_called_once_with(True)
                    self.assertEqual(self.command(f"ABORT,{test_id}", 2),
                                     f"ACK,{test_id},ABORT")
                    self.assertEqual(wiring.mock_calls[-2:],
                                     [getattr(call, prefix).release(), call.selector.release()])

    def test_selector_io_error_releases_drive_and_selector(self):
        wiring = Mock()
        wiring.selector.drive.side_effect = OSError("cannot select fault resistor")
        self.station = Station(8, divider_hardware=wiring.divider, fault_selector=wiring.selector)
        with self.assertRaises(OSError):
            self.command("PREPARE,failed,DIVIDER,WRONG_VALUE")
        self.station.stop("hardware error")
        self.assertEqual(wiring.mock_calls, [
            call.divider.acquire(), call.selector.acquire(), call.selector.drive(True),
            call.divider.release(), call.selector.release(),
        ])
        self.assertEqual(self.command("START,failed,DIVIDER"), "ERROR,failed,test_already_ended")

    def test_physical_divider_no_signal_without_selector(self):
        divider = Mock()
        self.station = Station(8, divider_hardware=divider)
        self.assertEqual(self.command("PREPARE,quiet,DIVIDER,NO_SIGNAL"), "ACK,quiet,PREPARE")
        self.assertEqual(self.command("START,quiet,DIVIDER", 1), "ACK,quiet,START")
        self.assertEqual(divider.mock_calls, [call.acquire()])
        self.assertIsNone(self.station.update(9))
        self.assertEqual(divider.mock_calls, [call.acquire(), call.release()])

    def test_simulated_adc_cannot_authorize_physical_stimulus(self):
        hardware = Mock()
        self.station = Station(8, hardware, 0.10, relay_baseline=True)
        self.command("PREPARE,rc-live,RC,NONE")
        nonce = self.station.baseline_probe(0).split(",")[-1]
        self.assertEqual(self.command(f"RC_BASELINE,rc-live,{nonce},ADC_REQUIRED", 0.1),
                         "ERROR,rc-live,board2_adc_required")
        self.assertIsNone(self.station.active)
        hardware.drive.assert_not_called()
        hardware.release.assert_called_once()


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
