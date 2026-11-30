import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from publisher import GpioPublisher, State, interpret, manual_state, read_state


def status(phase, connected=True, result=None, cleanup="confirmed"):
    return {"state": phase, "board2_connected": connected, "board3_connected": True,
            "cleanup_acknowledgements": {"board2": cleanup, "board3": cleanup},
            "measurement_result": {"status": result}}


class StatusTests(unittest.TestCase):
    def test_all_controller_mappings(self):
        for phase, connected, result, cleanup, expected in (
            ("IDLE", False, None, "not_started", State.DISCONNECTED),
            ("IDLE", True, None, "not_started", State.READY),
            ("PREPARING", True, None, "not_started", State.PREPARING),
            ("ARMING", True, None, "not_started", State.PREPARING),
            ("RUNNING", True, "PASS", "pending", State.RUNNING),
            ("COMPLETED", True, "PASS", "confirmed", State.PASS),
            ("COMPLETED", True, "FAIL", "confirmed", State.FAIL),
            ("COMPLETED", False, "PASS", "confirmed", State.DISCONNECTED),
            ("COMPLETED", True, "PASS", "pending", State.ERROR),
            ("COMPLETED", True, "PASS", "unconfirmed", State.ERROR),
            ("COMPLETED", True, None, "confirmed", State.ERROR),
            ("ABORTED", True, None, "confirmed", State.ABORTED),
            ("ABORTED", True, None, "pending", State.ERROR),
            ("FAILED", True, "PASS", "confirmed", State.ERROR),
            ("FAILED", False, None, "unconfirmed", State.ERROR),
        ):
            with self.subTest(phase=phase, expected=expected):
                self.assertEqual(interpret(status(phase, connected, result, cleanup)),
                                 expected)

    def test_gpio_frame_has_start_payload_complement_and_stop(self):
        output = GpioPublisher.__new__(GpioPublisher)
        wire = Mock()
        output.data, output.clock = wire.data, wire.clock
        with patch("publisher.time.sleep") as timing:
            output.send(State.PASS)
        expected = [call.data.set_value(0)]
        for bit in (0, 0, 1, 0, 1, 1, 1, 0, 1, 0, 0):
            expected.extend((call.clock.set_value(0), call.data.set_value(bit),
                             call.clock.set_value(1)))
        expected.append(call.data.set_value(1))
        self.assertEqual(wire.mock_calls, expected)
        self.assertEqual(timing.call_args_list, [call(0.005)] * len(expected))

    def test_close_releases_gpio_if_shutdown_frame_fails(self):
        output = GpioPublisher.__new__(GpioPublisher)
        output.data, output.clock, output.resources = Mock(), Mock(), Mock()
        with patch("publisher.time.sleep"), \
             patch.object(output, "send", side_effect=OSError("GPIO failed")) as send:
            with self.assertRaises(OSError):
                output.close()
        send.assert_called_once_with(State.OFF)
        output.resources.close.assert_called_once()

    def test_controller_timeout_and_invalid_status(self):
        with patch("publisher.controller_status", side_effect=TimeoutError):
            self.assertEqual(read_state(), State.ERROR)
        with patch("publisher.controller_status", return_value={"state": "unknown"}):
            self.assertEqual(read_state(), State.ERROR)

    def test_identification_sequence(self):
        self.assertEqual([manual_state("identify", second, 10) for second in range(0, 10, 2)],
                         [State.RED, State.GREEN, State.BLUE, State.WHITE, State.ANIMATION])
        self.assertEqual(manual_state("off", 0, 5), State.OFF)
        self.assertEqual(
            [manual_state("primaries-5", second, 15) for second in (0, 4.99, 5, 9.99, 10, 14.99)],
            [State.RED_5, State.RED_5, State.GREEN_5, State.GREEN_5, State.BLUE_5, State.BLUE_5],
        )


if __name__ == "__main__":
    unittest.main()
