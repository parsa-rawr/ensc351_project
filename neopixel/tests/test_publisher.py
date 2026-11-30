import sys
import os
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from publisher import Publisher, State, interpret, manual_state, read_state


def status(phase, connected=True, result=None, cleanup="confirmed"):
    return {"state": phase, "board2_connected": connected, "board3_connected": True,
            "cleanup_acknowledgements": {"board2": cleanup, "board3": cleanup},
            "measurement_result": {"status": result}}


class StatusTests(unittest.TestCase):
    def test_all_controller_mappings(self):
        for phase, connected, result, cleanup, initial, expected in (
            ("IDLE", False, None, "not_started", True, State.STARTUP),
            ("IDLE", False, None, "not_started", False, State.DISCONNECTED),
            ("IDLE", True, None, "not_started", False, State.READY),
            ("PREPARING", True, None, "not_started", False, State.PREPARING),
            ("ARMING", True, None, "not_started", False, State.PREPARING),
            ("RUNNING", True, "PASS", "pending", False, State.RUNNING),
            ("COMPLETED", True, "PASS", "confirmed", False, State.PASS),
            ("COMPLETED", True, "FAIL", "confirmed", False, State.FAIL),
            ("COMPLETED", False, "PASS", "confirmed", False, State.DISCONNECTED),
            ("COMPLETED", True, "PASS", "unconfirmed", False, State.ERROR),
            ("ABORTED", True, None, "confirmed", False, State.ABORTED),
            ("FAILED", True, "FAIL", "confirmed", False, State.ERROR),
            ("FAILED", False, None, "unconfirmed", False, State.ERROR),
        ):
            with self.subTest(phase=phase, expected=expected):
                self.assertEqual(interpret(status(phase, connected, result, cleanup), initial),
                                 expected)

    def test_missing_or_busy_hardware_recovers(self):
        output = Publisher("test.r5f", 20)
        with patch("publisher.endpoint", side_effect=OSError("missing")):
            self.assertFalse(output.send(State.READY))
        with patch("publisher.endpoint", return_value="/dev/rpmsg9"), \
             patch("publisher.os.open", return_value=5) as opening, \
             patch("publisher.os.close"), \
             patch("publisher.os.write", side_effect=[BlockingIOError("busy"), 20]) as write:
            self.assertFalse(output.send(State.PASS))
            self.assertTrue(output.send(State.PASS, 42))
            self.assertTrue(opening.call_args.args[1] & os.O_NONBLOCK)
            packet = write.call_args.args[1]
            self.assertEqual(packet[:8], b"CCNP\x01\x05\x14\x00")
            self.assertEqual(packet[-4:], b"*\x00\x00\x00")
            output.close()

    def test_controller_timeout_and_invalid_status(self):
        with patch("publisher.controller_status", side_effect=TimeoutError):
            self.assertEqual(read_state(True), (State.STARTUP, 0, False))
            self.assertEqual(read_state(False), (State.STALE, 0, False))
        with patch("publisher.controller_status", return_value={"state": "unknown"}):
            self.assertEqual(read_state(False), (State.STALE, 0, False))

    def test_identification_sequence(self):
        self.assertEqual([manual_state("identify", second, 10) for second in range(0, 10, 2)],
                         [State.RED, State.GREEN, State.BLUE, State.WHITE, State.ANIMATION])
        self.assertEqual(manual_state("off", 0, 5), State.OFF)


if __name__ == "__main__":
    unittest.main()
