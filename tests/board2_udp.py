"""Exercise Board 2 as a controller using real UDP sockets and simulated inputs."""

import contextlib
import json
import signal
import socket
import subprocess
import sys
import time

BOARD = ("127.0.0.1", 35102)


def send(client, message):
    client.sendto(message.encode("ascii"), BOARD)


def receive(client):
    payload, sender = client.recvfrom(1450)
    assert sender == BOARD, sender
    return payload.decode("ascii")


def expect(client, message):
    actual = receive(client)
    assert actual == message, (message, actual)


def decode_result(client, test_id, kind, fault):
    raw = receive(client)
    verb, actual_id, payload = raw.split(",", 2)
    assert (verb, actual_id) == ("RESULT", test_id), raw
    result = json.loads(payload)
    assert result["simulated"] and result["test_type"] == kind, result
    assert result["fault"] == fault, result
    assert result["status"] == ("PASS" if fault == "NONE" else "FAIL"), result
    timing = result["sample_interval_ms"]
    assert 0 < timing["min"] <= timing["mean"] <= timing["max"], timing
    assert timing["count"] > 0
    assert timing["jitter_pp"] == 0, timing  # Simulation uses scheduled sample times.
    assert abs(timing["jitter_pp"] - (timing["max"] - timing["min"])) < 0.000002
    return raw, result


@contextlib.contextmanager
def station(scenario, *options):
    with subprocess.Popen(
        [sys.argv[1], "--simulate", "--scenario", scenario, *options],
        stdout=subprocess.PIPE, text=True,
    ) as process, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        assert "listening" in process.stdout.readline(), "Failed to start Board 2"
        client.settimeout(10)
        try:
            yield client
        finally:
            process.send_signal(signal.SIGTERM)
            assert process.wait(timeout=2) == 0


def arm(client, test_id, kind):
    send(client, f"ARM,{test_id},{kind}")
    expect(client, f"ACK,{test_id},ARM")


def expect_silence(client, seconds=0.7):
    timeout = client.gettimeout()
    client.settimeout(seconds)
    try:
        unexpected = receive(client)
    except socket.timeout:
        return
    finally:
        client.settimeout(timeout)
    raise AssertionError(f"Unexpected datagram {unexpected!r}")


with station("normal", "--divider-v", "1.47") as client:
    arm(client, "tight", "DIVIDER,10")
    send(client, "ARM,tight,DIVIDER,15")
    expect(client, "ERROR,tight,TOLERANCE_MISMATCH")
    _, tight = decode_result(client, "tight", "DIVIDER", "WRONG_VALUE")
    send(client, "ACK,tight,RESULT")
    arm(client, "loose", "DIVIDER,15")
    _, loose = decode_result(client, "loose", "DIVIDER", "NONE")
    assert tight["tolerance_pct"] == 10 and loose["tolerance_pct"] == 15
    assert tight["measured_v"] == loose["measured_v"]
    send(client, "ACK,loose,RESULT")
    arm(client, "custom-divider", "DIVIDER,5,22000,21000")
    send(client, "ARM,custom-divider,DIVIDER,5,22000,19000")
    expect(client, "ERROR,custom-divider,COMPONENT_MISMATCH")
    _, custom = decode_result(client, "custom-divider", "DIVIDER", "NONE")
    assert custom["components"] == [22000, 21000] and custom["expected_v"] == 1.611628
    assert custom["measured_v"] == tight["measured_v"]
    send(client, "ACK,custom-divider,RESULT")
    send(client, "ARM,bad-rc,RC,0,50000,1")
    expect(client, "ERROR,bad-rc,BAD_COMMAND")

with station("normal") as client, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as stranger:
    stranger.settimeout(1)
    send(client, "PING,discovery-42")
    expect(client, "PONG,2,discovery-42")
    send(client, "ARM,malformed,DIVIDER,WRONG_VALUE")
    expect(client, "ERROR,malformed,BAD_COMMAND")
    arm(client, "divider-1", "DIVIDER")
    arm(client, "divider-1", "DIVIDER")
    send(client, "ARM,divider-1,RC")
    expect(client, "ERROR,divider-1,TEST_TYPE_MISMATCH")
    send(client, "ARM,different,RC")
    expect(client, "ERROR,different,BUSY")
    raw, data = decode_result(client, "divider-1", "DIVIDER", "NONE")
    assert abs(data["measured_v"] - 1.65) < 0.005, data

    send(stranger, "ACK,divider-1,RESULT")
    expect(stranger, "ERROR,divider-1,CONTROLLER_MISMATCH")
    arm(client, "divider-1", "DIVIDER")
    expect(client, raw)
    send(client, "ABORT,divider-1")
    expect(client, "ACK,divider-1,ABORT")
    expect(client, raw)
    send(client, "ACK,divider-1,RESULT")
    arm(client, "divider-1", "DIVIDER")
    expect_silence(client)

    arm(client, "rc-cancelled", "RC")
    send(client, "ABORT,rc-cancelled")
    expect(client, "ACK,rc-cancelled,ABORT")
    send(client, "ABORT,rc-cancelled")
    expect(client, "ACK,rc-cancelled,ABORT")
    send(client, "ARM,rc-cancelled,RC")
    expect(client, "ERROR,rc-cancelled,ABORTED")

    send(client, "ABORT,early")
    expect(client, "ACK,early,ABORT")
    send(client, "ARM,early,PWM")
    expect(client, "ERROR,early,ABORTED")

    armed_at = time.monotonic()
    rc_id = "rc-" + "2" * 125
    arm(client, rc_id, "RC")
    packet, data = decode_result(client, rc_id, "RC", "NONE")
    assert len(packet.encode("utf-8")) < 1450
    samples = data["samples"]
    assert 15 <= len(samples) <= 22, samples
    assert set(sample["phase"] for sample in samples) == {"prepare", "charge", "discharge"}
    assert all(a["t_s"] < b["t_s"] for a, b in zip(samples, samples[1:])), samples
    assert max(sample["v"] for sample in samples) > 3.2
    assert samples[-1]["phase"] == "discharge" and samples[-1]["v"] < 0.1
    # Simulated stimulus waits 200 ms, then drives high and low for 3.5 s each.
    # RESULT makes the controller end the run, so it must wait through both phases.
    assert time.monotonic() - armed_at >= 7.1, data
    for key in ("charge_tau_s", "discharge_tau_s"):
        assert abs(data[key] - 0.5) < 0.02, data
    send(client, f"ACK,{rc_id},RESULT")

    arm(client, "pwm-3", "PWM")
    _, data = decode_result(client, "pwm-3", "PWM", "NONE")
    assert abs(data["frequency_hz"] - 20) < 0.5 and data["cycles"] >= 18, data
    assert abs(data["duty_cycle_pct"] - 50) < 2 and data["expected_duty_cycle_pct"] == 50, data
    send(client, "ACK,pwm-3,RESULT")

for scenario, kind, expected_fault in (
    ("divider-wrong", "DIVIDER", "WRONG_VALUE"),
    ("rc-fast", "RC", "WRONG_VALUE"),
    ("pwm-wrong", "PWM", "WRONG_FREQ"),
    ("pwm-duty", "PWM", "WRONG_VALUE"),
    ("no-signal", "RC", "NO_SIGNAL"),
):
    with station(scenario) as client:
        arm(client, "fault-test", kind)
        _, data = decode_result(client, "fault-test", kind, expected_fault)
        if scenario == "pwm-duty":
            assert abs(data["frequency_hz"] - 20) < 0.5, data
            assert abs(data["duty_cycle_pct"] - 30) < 2, data
            assert data["message"] == "PWM duty cycle outside tolerance"
        if scenario == "no-signal":
            assert data["charge_tau_s"] is None and data["discharge_tau_s"] is None
            assert [sample["phase"] for sample in data["samples"]] == ["prepare", "prepare"]

with station("pwm-inverted", "--pwm-active-low", "--pwm-duty", "30") as client:
    arm(client, "inverted-pwm", "PWM")
    _, data = decode_result(client, "inverted-pwm", "PWM", "NONE")
    assert abs(data["duty_cycle_pct"] - 30) < 2, data
    assert abs(data["frequency_hz"] - 20) < 0.5, data

with station("adc-error") as client:
    for _ in range(2):
        send(client, "ARM,broken,RC")
        expect(client, "ERROR,broken,ADC_READ")

print("PASS: Board 2 UDP workflow, idempotency, retention, abort, and fault classification")
