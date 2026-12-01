"""UDP integration tests for the controller and its two local mock stations."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time


CONTROLLER = str(Path(sys.argv[1]).resolve())
MOCK = str(Path(sys.argv[2]).resolve())
CLI = str(Path(MOCK).with_name("controller_cli.py"))


class Fixture:
    def __init__(self, board2=True, board3=True, board2_args=(), board3_args=(),
                 command_timeout=120, measurement_timeout=1200, cleanup_timeout=200,
                 retries=2, audio_fifo=""):
        self.processes = {}
        self.controller_args = [CONTROLLER, "--command-timeout-ms", str(command_timeout),
                                "--cleanup-timeout-ms", str(cleanup_timeout),
                                "--measurement-timeout-ms", str(measurement_timeout),
                                "--retries", str(retries)]
        self.client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.client.bind(("127.0.0.1", 0))
        self.client.settimeout(0.35)
        if board2:
            self.start_board(2, board2_args)
        if board3:
            self.start_board(3, board3_args)
        self.controller = subprocess.Popen(self.controller_args, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True, bufsize=1,
                                           env={**os.environ, "CIRCUITCHECK_AUDIO_FIFO": audio_fifo})
        self.processes["controller"] = self.controller

    def start_board(self, number, extra=()):
        process = subprocess.Popen([sys.executable, MOCK, "--board", str(number), *extra],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, bufsize=1)
        self.processes[f"board{number}"] = process
        return process

    def request(self, message, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.client.sendto(message.encode(), ("127.0.0.1", 35100))
            try:
                packet, _ = self.client.recvfrom(16384)
                return json.loads(packet.decode())
            except socket.timeout:
                continue
        raise AssertionError(f"no JSON response to {message!r}")

    def wait_online(self, both=True, timeout=4.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self.request("STATUS")
            if ((status["board2_connected"] and status["board3_connected"])
                    if both else status["board3_connected"]):
                return status
            time.sleep(0.05)
        raise AssertionError(f"boards did not come online: {status}")

    def wait_state(self, test_id, expected, timeout=4.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self.request(f"GET_RESULT,{test_id}")
            if status["state"] == expected:
                return status
            time.sleep(0.04)
        raise AssertionError(f"test {test_id} did not reach {expected}: {status}")

    def run(self, request_id="case", test_type="RC", fault="NONE"):
        response = self.request(f"RUN,{request_id},{test_type},{fault}")
        assert response.get("test_id"), response
        return response

    @staticmethod
    def finish(process, signal_number=signal.SIGTERM):
        if process.poll() is None:
            process.send_signal(signal_number)
        try:
            output, _ = process.communicate(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate(timeout=2)
            raise AssertionError(f"process did not stop cleanly: {output}")
        return output

    def close(self):
        for process in reversed(list(self.processes.values())):
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
        for process in reversed(list(self.processes.values())):
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=2)
        self.client.close()


def successful_sequence():
    f = Fixture(board2_args=("--duplicate-acks", "--inject-late-acks"),
                board3_args=("--duplicate-acks", "--inject-late-acks"))
    try:
        f.wait_online()
        response = f.run()
        rejected = f.request("RUN,parallel,RC,NONE")
        assert "another test is active" in rejected["error_message"], rejected
        result = f.wait_state(response["test_id"], "COMPLETED")
        assert result["measurement_result"]["status"] == "PASS", result
        assert result["measurement_result"]["simulated"] is True, result
        assert result["test_progress"] == "complete", result
        assert result["network_latency_ms"]["board2"]["samples"] >= 1, result
        assert result["cleanup_acknowledgements"] == {
            "board2": "confirmed", "board3": "confirmed"}, result
        board2_output = Fixture.finish(f.processes["board2"])
        board3_output = Fixture.finish(f.processes["board3"])
        assert board2_output.count("armed ") == 1, board2_output
        assert board3_output.count("prepared ") == 1, board3_output
        assert board3_output.count("started ") == 1, board3_output
        assert board3_output.count("stopped stimulus") == 1, board3_output
    finally:
        f.close()


def relays_rc_baseline_during_prepare():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as board2, \
         socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as board3:
        for board, port in ((board2, 35102), (board3, 35103)):
            board.bind(("127.0.0.1", port))
            board.settimeout(2)

        def receive(board, prefix):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                packet, peer = board.recvfrom(256)
                assert peer == ("127.0.0.1", 35101), peer
                if packet.startswith(prefix):
                    return packet
            raise AssertionError(f"No {prefix!r} packet")

        def send(board, packet):
            board.sendto(packet, ("127.0.0.1", 35101))

        f = Fixture(board2=False, board3=False, command_timeout=1000)
        try:
            for board, number in ((board2, b"2"), (board3, b"3")):
                ping = receive(board, b"PING,")
                send(board, b"PONG," + number + b"," + ping.split(b",", 1)[1])
            f.wait_online()
            test_id = f.run("rc-relay")["test_id"].encode()
            assert receive(board3, b"PREPARE,") == b"PREPARE," + test_id + b",RC,NONE"
            fields = test_id + b",0123456789abcdef"
            send(board3, b"RC_PROBE," + fields)
            assert receive(board2, b"RC_PROBE,") == b"RC_PROBE," + fields
            reply = b"RC_BASELINE," + fields + b",18"
            send(board2, reply)
            assert receive(board3, b"RC_BASELINE,") == reply
            send(board3, b"ACK," + test_id + b",PREPARE")
            assert receive(board2, b"ARM,") == b"ARM," + test_id + b",RC"
            f.request("ABORT," + test_id.decode())
            for board in (board2, board3):
                assert receive(board, b"ABORT,") == b"ABORT," + test_id
                send(board, b"ACK," + test_id + b",ABORT")
            f.wait_state(test_id.decode(), "ABORTED")
        finally:
            f.close()


def duplicate_controller_instances_are_rejected():
    f = Fixture()
    try:
        f.wait_online()
        duplicate = subprocess.run(f.controller_args, capture_output=True, text=True,
                                   timeout=3)
        assert duplicate.returncode != 0, duplicate
        assert "controller socket setup" in duplicate.stderr, duplicate.stderr
        assert "Address already in use" in duplicate.stderr, duplicate.stderr
        assert f.controller.poll() is None, "original controller exited after duplicate bind"
        status = f.request("STATUS")
        assert status["board2_connected"] and status["board3_connected"], status
        assert f.controller.poll() is None, "original controller stopped responding to STATUS"
    finally:
        f.close()


def sequential_runs():
    f = Fixture()
    try:
        f.wait_online()
        ids = []
        for index in range(1, 4):
            response = f.run(f"sequential-{index}", "DIVIDER", "NONE")
            ids.append(response["test_id"])
            result = f.wait_state(response["test_id"], "COMPLETED")
            assert result["measurement_result"]["status"] == "PASS", result
        assert len(set(ids)) == 3, ids
        board2_output = Fixture.finish(f.processes["board2"])
        board3_output = Fixture.finish(f.processes["board3"])
        assert board2_output.count("armed ") == 3, board2_output
        assert board3_output.count("started ") == 3, board3_output
    finally:
        f.close()


def seeded_delay_and_loss_stress():
    f = Fixture(
        board2_args=("--seed", "4102", "--delay-min-ms", "250", "--delay-max-ms", "1500",
                     "--loss-rate", "0.12"),
        board3_args=("--seed", "4103", "--delay-min-ms", "250", "--delay-max-ms", "1500",
                     "--loss-rate", "0.12", "--drop", "PREPARE=1"),
        command_timeout=2000, measurement_timeout=12000, cleanup_timeout=2000, retries=3)
    try:
        started = time.monotonic()
        f.wait_online(timeout=7)
        response = f.run("seeded-stress", "RC", "NONE")
        result = f.wait_state(response["test_id"], "COMPLETED", timeout=20)
        elapsed_ms = (time.monotonic() - started) * 1000
        assert result["measurement_result"]["status"] == "PASS", result
        assert result["cleanup_acknowledgements"] == {
            "board2": "confirmed", "board3": "confirmed"}, result
        latency = result["network_latency_ms"]
        for board in ("board2", "board3"):
            assert latency[board]["minimum"] >= 250, latency
            assert latency[board]["maximum"] <= 1700, latency
        board2_output = Fixture.finish(f.processes["board2"])
        board3_output = Fixture.finish(f.processes["board3"])
        controller_output = Fixture.finish(f.controller)
        loss_count = board2_output.count("intermittent loss dropped")
        loss_count += board3_output.count("intermittent loss dropped")
        retry_count = controller_output.count("RETRY ")
        assert loss_count > 0, (board2_output, board3_output)
        assert retry_count >= 1, controller_output
        print("STRESS_MEASURED "
              f"elapsed_ms={elapsed_ms:.1f} "
              f"pong_min_ms={min(latency['board2']['minimum'], latency['board3']['minimum']):.1f} "
              f"pong_max_ms={max(latency['board2']['maximum'], latency['board3']['maximum']):.1f} "
              f"seeded_loss_drops={loss_count} command_retries={retry_count} "
              f"result={result['measurement_result']['status']}")
    finally:
        f.close()


def dashboard_cli_commands():
    f = Fixture(board2_args=("--result-delay-ms", "2500"), measurement_timeout=6000)
    try:
        f.wait_online()
        status = subprocess.run([sys.executable, CLI, "status"], capture_output=True,
                                text=True, timeout=4)
        assert status.returncode == 0, (status.stdout, status.stderr)
        assert json.loads(status.stdout)["board2_connected"] is True

        started = subprocess.run([sys.executable, CLI, "--timeout", "2", "run", "DIVIDER",
                                  "--request-id", "cli-run-1", "--wait", "--wait-timeout", "8"],
                                 capture_output=True, text=True, timeout=12)
        assert started.returncode == 0, (started.stdout, started.stderr)
        completed = json.loads(started.stdout)
        assert completed["state"] == "COMPLETED", completed
        test_id = completed["current_test_id"]

        fetched = subprocess.run([sys.executable, CLI, "result", test_id],
                                 capture_output=True, text=True, timeout=4)
        assert fetched.returncode == 0, (fetched.stdout, fetched.stderr)
        assert json.loads(fetched.stdout)["measurement_result"]["status"] == "PASS"

        active = f.run("cli-abort", "RC", "NONE")
        aborted = subprocess.run([sys.executable, CLI, "abort", active["test_id"],
                                  "--wait", "--wait-timeout", "5"],
                                 capture_output=True, text=True, timeout=8)
        assert aborted.returncode == 0, (aborted.stdout, aborted.stderr)
        assert json.loads(aborted.stdout)["state"] == "ABORTED"
    finally:
        f.close()


def cli_abort_waits_for_bilateral_cleanup():
    f = Fixture(board2_args=("--no-result", "--drop", "ABORT=1"),
                board3_args=("--drop", "ABORT=1"),
                cleanup_timeout=1200, measurement_timeout=8000)
    process = None
    try:
        f.wait_online()
        started = f.run("cli-abort-pending", "RC", "NONE")
        f.wait_state(started["test_id"], "RUNNING")
        cli_started = time.monotonic()
        process = subprocess.Popen(
            [sys.executable, CLI, "--timeout", "0.5", "abort", started["test_id"],
             "--wait", "--wait-timeout", "5"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        pending = None
        deadline = cli_started + 1.0
        while time.monotonic() < deadline and process.poll() is None:
            pending = f.request(f"GET_RESULT,{started['test_id']}")
            if pending["test_progress"] == "aborting_stimulus":
                break
            time.sleep(0.02)

        assert pending is not None, "no controller status observed during CLI abort wait"
        assert pending["state"] == "RUNNING", pending
        assert pending["test_progress"] == "aborting_stimulus", pending
        assert pending["error_message"] == "abort requested by dashboard", pending
        assert pending["cleanup_acknowledgements"] == {
            "board2": "pending", "board3": "pending"}, pending
        assert process.poll() is None, "CLI returned before cleanup acknowledgements arrived"

        stdout, stderr = process.communicate(timeout=7)
        elapsed = time.monotonic() - cli_started
        assert process.returncode == 0, (process.returncode, stdout, stderr)
        result = json.loads(stdout)
        assert result["state"] == "ABORTED", result
        assert result["cleanup_acknowledgements"] == {
            "board2": "confirmed", "board3": "confirmed"}, result
        assert elapsed >= 0.8, elapsed
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate(timeout=2)
        f.close()


def cli_wait_timeout_and_terminal_errors_keep_exit_codes():
    f = Fixture(board2_args=("--no-result", "--drop", "ABORT=all"),
                board3_args=("--drop", "ABORT=all"),
                cleanup_timeout=300, measurement_timeout=8000, retries=0)
    try:
        f.wait_online()
        first = f.run("cli-abort-timeout", "RC", "NONE")
        f.wait_state(first["test_id"], "RUNNING")
        timed_out = subprocess.run(
            [sys.executable, CLI, "--timeout", "0.5", "abort", first["test_id"],
             "--wait", "--wait-timeout", "0.05"],
            capture_output=True, text=True, timeout=4)
        timeout_status = json.loads(timed_out.stdout)
        assert timed_out.returncode == 1, (timed_out.returncode, timeout_status,
                                           timed_out.stderr)
        assert timeout_status["state"] == "RUNNING", timeout_status
        assert timeout_status["client_wait_timeout"] is True, timeout_status
        assert timeout_status["error_message"] == "abort requested by dashboard", timeout_status

        cleanup_failure = f.wait_state(first["test_id"], "FAILED", timeout=2)
        assert cleanup_failure["test_progress"] == "cleanup_failed", cleanup_failure
        assert "ABORT unconfirmed" in cleanup_failure["error_message"], cleanup_failure

        second = f.run("cli-abort-cleanup-failed", "RC", "NONE")
        f.wait_state(second["test_id"], "RUNNING")
        failed = subprocess.run(
            [sys.executable, CLI, "--timeout", "0.5", "abort", second["test_id"],
             "--wait", "--wait-timeout", "3"],
            capture_output=True, text=True, timeout=5)
        failed_status = json.loads(failed.stdout)
        assert failed.returncode == 2, (failed.returncode, failed_status, failed.stderr)
        assert failed_status["state"] == "FAILED", failed_status
        assert "ABORT unconfirmed" in failed_status["error_message"], failed_status
    finally:
        f.close()


def faulty_result_and_duplicate_request():
    f = Fixture(board2_args=("--result-status", "FAIL", "--failure-reason",
                             "signal_missing", "--duplicate-result"))
    try:
        f.wait_online()
        first = f.run("same-request", "DIVIDER", "WRONG_VALUE")
        conflicting = f.request("RUN,same-request,RC,NONE")
        assert conflicting.get("test_id") is None, conflicting
        assert "different test settings" in conflicting["error_message"], conflicting
        second = f.run("same-request", "DIVIDER", "WRONG_VALUE")
        assert first["test_id"] == second["test_id"], (first, second)
        assert second["duplicate_request"] is True, second
        result = f.wait_state(first["test_id"], "COMPLETED")
        assert result["measurement_result"]["status"] == "FAIL", result
        assert result["measurement_result"]["failure_reason"] == "signal_missing", result
        again = f.run("same-request", "DIVIDER", "WRONG_VALUE")
        assert again["test_id"] == first["test_id"] and again["duplicate_request"], again
        board2_output = Fixture.finish(f.processes["board2"])
        assert "sent RESULT" in board2_output, board2_output
        assert board2_output.count("received result ACK") >= 2, board2_output
    finally:
        f.close()


def command_retry_and_measurement_timeout():
    f = Fixture(board3_args=("--drop", "PREPARE=1"), command_timeout=100,
                measurement_timeout=500, retries=2)
    try:
        f.wait_online()
        response = f.run("retry")
        result = f.wait_state(response["test_id"], "COMPLETED")
        assert result["measurement_result"]["status"] == "PASS", result
        output = Fixture.finish(f.processes["board3"])
        assert "deliberately dropped PREPARE" in output, output
        assert output.count("prepared ") == 1, output
        assert output.count(",PREPARE") == 1, output
    finally:
        f.close()

    f = Fixture(board2_args=("--no-result",), command_timeout=100,
                measurement_timeout=450, retries=1)
    try:
        f.wait_online()
        response = f.run("measurement-timeout")
        result = f.wait_state(response["test_id"], "FAILED", timeout=3)
        assert "measurement timeout" in result["error_message"], result
        assert result["test_progress"] == "failed", result
        assert result["cleanup_acknowledgements"] == {
            "board2": "confirmed", "board3": "confirmed"}, result
    finally:
        f.close()


def requested_abort():
    f = Fixture(board2_args=("--result-delay-ms", "2500"))
    try:
        f.wait_online()
        response = f.run("cancel")
        reply = f.request(f"ABORT,{response['test_id']}")
        assert reply["current_test_id"] == response["test_id"], reply
        result = f.wait_state(response["test_id"], "ABORTED")
        assert result["test_progress"] == "aborted", result
        assert result["cleanup_acknowledgements"] == {
            "board2": "confirmed", "board3": "confirmed"}, result
    finally:
        f.close()


def validation_and_source_endpoint():
    f = Fixture(board2=False, board3=True)
    try:
        f.wait_online(both=False)
        malformed = f.request("RUN,request-only")
        assert malformed["error_message"] == "RUN requires request_id,test_type,fault", malformed
        invalid = f.request("RUN,bad,PWM,WRONG_VALUE")
        assert "unsupported" in invalid["error_message"], invalid
        attacker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        attacker.sendto(b"PONG,2,123", ("127.0.0.1", 35101))
        attacker.sendto(b"ACK,fake,ARM", ("127.0.0.1", 35101))
        attacker.close()
        time.sleep(0.15)
        status = f.request("STATUS")
        assert status["board2_connected"] is False, status
        refused = f.request("RUN,offline,RC,NONE")
        assert refused.get("test_id") is None and "online" in refused["error_message"], refused
    finally:
        f.close()


def heartbeat_disconnect_and_reconnect():
    f = Fixture()
    try:
        f.wait_online()
        board3 = f.processes["board3"]
        board3_output = Fixture.finish(board3)
        deadline = time.monotonic() + 4.0
        offline = None
        while time.monotonic() < deadline:
            offline = f.request("STATUS")
            if not offline["board3_connected"]:
                break
            time.sleep(0.1)
        assert offline and not offline["board3_connected"], offline
        f.start_board(3)
        status = f.wait_online(timeout=3.0)
        assert status["board3_connected"], status
        assert "listening" in board3_output, board3_output
    finally:
        f.close()


def graceful_shutdown_sends_abort():
    f = Fixture(board2_args=("--no-result",), measurement_timeout=5000)
    try:
        f.wait_online()
        f.run("shutdown")
        time.sleep(0.1)
        output = Fixture.finish(f.controller, signal.SIGTERM)
        f.processes.pop("controller", None)
        assert f.controller.returncode == 0, output
        board2_output = Fixture.finish(f.processes["board2"])
        board3_output = Fixture.finish(f.processes["board3"])
        assert "stopped acquisition" in board2_output, board2_output
        assert "stopped stimulus" in board3_output, board3_output
    finally:
        f.close()


def heartbeat_during_measurement_and_cleanup():
    f = Fixture(board2_args=("--result-delay-ms", "1300", "--drop", "ABORT=all"),
                cleanup_timeout=300, measurement_timeout=3000, retries=2)
    try:
        f.wait_online()
        response = f.run("heartbeat-active")
        time.sleep(1.15)
        measuring = f.request("STATUS")
        assert measuring["board2_connected"] and measuring["board3_connected"], measuring
        assert measuring["network_latency_ms"]["board2"]["samples"] >= 2, measuring
        result = f.wait_state(response["test_id"], "FAILED", timeout=4)
        assert result["measurement_result"]["status"] == "PASS", result
        assert result["cleanup_acknowledgements"] == {
            "board2": "unconfirmed", "board3": "confirmed"}, result
        assert "Board 2" in result["error_message"], result
        assert result["board3_connected"] is True, result
        board2_output = Fixture.finish(f.processes["board2"])
        board3_output = Fixture.finish(f.processes["board3"])
        assert board2_output.count("deliberately dropped ABORT") >= 1, board2_output
        assert board3_output.count("sent PONG,3,") >= 2, board3_output
    finally:
        f.close()


def board3_safe_stop_when_board2_is_unavailable():
    f = Fixture(board2_args=("--no-result",), cleanup_timeout=100,
                measurement_timeout=10000, retries=1)
    try:
        f.wait_online()
        response = f.run("board2-loss")
        deadline = time.monotonic() + 3.0
        progress = None
        while time.monotonic() < deadline:
            progress = f.request(f"GET_RESULT,{response['test_id']}")
            if progress["test_progress"] == "measuring":
                break
            time.sleep(0.04)
        assert progress and progress["test_progress"] == "measuring", progress
        Fixture.finish(f.processes["board2"])
        result = f.wait_state(response["test_id"], "FAILED", timeout=6)
        assert result["cleanup_acknowledgements"] == {
            "board2": "unconfirmed", "board3": "confirmed"}, result
        assert "Board 2 heartbeat lost" in result["error_message"], result
        f.start_board(2)
        f.wait_online(timeout=4)
        recovery = f.run("board2-reconnected")
        recovered = f.wait_state(recovery["test_id"], "COMPLETED")
        assert recovered["measurement_result"]["status"] == "PASS", recovered
        followup = f.run("after-recovery")
        followed = f.wait_state(followup["test_id"], "COMPLETED")
        assert followed["measurement_result"]["status"] == "PASS", followed
        board3_output = Fixture.finish(f.processes["board3"])
        assert board3_output.count("stopped stimulus") == 3, board3_output
        assert board3_output.count("sent PONG,3,") >= 2, board3_output
    finally:
        f.close()


def mock_board3_local_stimulus_timeout():
    f = Fixture(board2_args=("--no-result",),
                board3_args=("--max-stimulus-duration-ms", "100"),
                measurement_timeout=700)
    try:
        f.wait_online()
        response = f.run("local-watchdog")
        result = f.wait_state(response["test_id"], "FAILED", timeout=3)
        assert result["error_message"] == "measurement timeout", result
        board3_output = Fixture.finish(f.processes["board3"])
        assert "maximum stimulus duration expired; outputs forced safe" in board3_output, board3_output
    finally:
        f.close()


def voice_announcements():
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "events")
        os.mkfifo(path, 0o600)
        with os.fdopen(os.open(path, os.O_RDWR | os.O_NONBLOCK), "rb", buffering=0) as fifo:
            f = Fixture(audio_fifo=path, cleanup_timeout=700,
                        board2_args=("--duplicate-result", "--result-delay-ms", "1000"),
                        board3_args=("--drop", "ABORT=1"), measurement_timeout=3000, retries=1)
            try:
                def expect(*cues):
                    actual = (fifo.read(4096) or b"").decode().splitlines()
                    assert actual == list(cues), (actual, cues)

                f.wait_online()
                expect("ready")
                started = f.run("voice-pass", "DIVIDER")
                assert f.run("voice-pass", "DIVIDER")["duplicate_request"]
                expect("test_started")
                test_id = started["test_id"]
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    pending = f.request(f"GET_RESULT,{test_id}")
                    if pending["measurement_result"] is not None:
                        break
                    time.sleep(0.02)
                assert pending["measurement_result"]["status"] == "PASS", pending
                assert pending["cleanup_acknowledgements"]["board3"] == "pending", pending
                expect()  # The RESULT exists, but the diagnostic is still in cleanup.
                f.wait_state(test_id, "COMPLETED")
                expect("diagnostic_passed")

                active = f.run("voice-abort")
                f.request(f"ABORT,{active['test_id']}")
                f.wait_state(active["test_id"], "ABORTED")
                expect("test_started", "test_aborted")

                Fixture.finish(f.processes["board2"])
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline and f.request("STATUS")["board2_connected"]:
                    time.sleep(0.05)
                assert not f.request("STATUS")["board2_connected"]
                expect("board_disconnected")

                f.start_board(2, ("--drop", "ABORT=all"))
                f.wait_online()
                unconfirmed = f.run("voice-execution-error")
                result = f.wait_state(unconfirmed["test_id"], "FAILED")
                assert result["measurement_result"]["status"] == "PASS", result
                assert result["cleanup_acknowledgements"]["board2"] == "unconfirmed", result
                expect("test_started", "system_error")

                Fixture.finish(f.processes["board2"])
                replacement = f.start_board(2, ("--result-status", "FAIL", "--duplicate-result"))
                # The old station's heartbeat can keep it marked online during startup.
                assert "Board 2 listening" in replacement.stdout.readline()
                f.wait_online()
                failed = f.run("voice-diagnostic-fail")
                result = f.wait_state(failed["test_id"], "COMPLETED")
                assert result["measurement_result"]["status"] == "FAIL", result
                expect("test_started", "diagnostic_failed")

                os.unlink(path)  # Audio transport disappears, while UDP continues.
                silent = f.run("voice-unavailable")
                f.wait_state(silent["test_id"], "COMPLETED")
                expect()
            finally:
                f.close()


successful_sequence()
relays_rc_baseline_during_prepare()
duplicate_controller_instances_are_rejected()
sequential_runs()
seeded_delay_and_loss_stress()
dashboard_cli_commands()
cli_abort_waits_for_bilateral_cleanup()
cli_wait_timeout_and_terminal_errors_keep_exit_codes()
faulty_result_and_duplicate_request()
command_retry_and_measurement_timeout()
requested_abort()
validation_and_source_endpoint()
heartbeat_disconnect_and_reconnect()
graceful_shutdown_sends_abort()
heartbeat_during_measurement_and_cleanup()
board3_safe_stop_when_board2_is_unavailable()
mock_board3_local_stimulus_timeout()
voice_announcements()
print("PASS: controller sequencing, duplicate/late packets, bilateral cleanup, heartbeat, retries, timeouts, abort, validation, recovery, shutdown, mock local watchdog, and voice events.")
