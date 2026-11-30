"""Exercise the hardware-facing CLI against file-backed sysfs fixtures.

These fixtures verify parameter writes and cleanup, not electrical PWM behavior.
"""
import pathlib
import signal
import subprocess
import sys
import tempfile

binary = str(pathlib.Path(sys.argv[1]).resolve())
with tempfile.TemporaryDirectory() as directory:
    root = pathlib.Path(directory)
    channel = root / "channel"
    channel.mkdir()
    def reset():
        for name, value in {"enable": "0", "duty_cycle": "0",
                            "period": "0", "polarity": "normal"}.items():
            (channel / name).write_text(value + "\n")

    def args(*extra):
        return [binary, "--channel", str(channel), "--lock-file", str(root / "lock"), *extra]

    def value(name):
        return (channel / name).read_text().splitlines()[0]

    for duty in ("0", "50", "100"):
        reset()
        done = subprocess.run(args("--duty-percent", duty, "--seconds", "0"), capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert f"duty={int(duty) * 1000} ns" in done.stdout, done.stdout
        assert value("period") == "100000"
        assert value("duty_cycle") == "0" and value("enable") == "1"
        # Safe idle can be reacquired by the next invocation.
        assert subprocess.run(args("--seconds", "0"), capture_output=True).returncode == 0

    for option, invalid in [("--frequency", "nan"), ("--frequency", "0"),
                            ("--duty-percent", "101"), ("--duty-percent", "-1"),
                            ("--seconds", "61")]:
        reset()
        assert subprocess.run(args(option, invalid), capture_output=True).returncode == 2
        assert value("enable") == "0"

    reset()
    (channel / "enable").write_text("1\n")
    (channel / "duty_cycle").write_text("50000\n")
    assert subprocess.run(args("--seconds", "0"), capture_output=True).returncode == 2
    assert value("duty_cycle") == "50000"
    reset()
    (channel / "polarity").write_text("inversed\n")
    assert subprocess.run(args("--seconds", "0"), capture_output=True).returncode == 2
    reset()
    (channel / "period").unlink()
    assert subprocess.run(args("--seconds", "0"), capture_output=True).returncode == 2
    assert subprocess.run([binary, "--channel", "/nonexistent"], capture_output=True).returncode == 2

    reset()
    with subprocess.Popen(args("--duty-percent", "50", "--seconds", "60"),
                          stdout=subprocess.PIPE, text=True) as running:
        assert "duty=50000 ns" in running.stdout.readline()
        busy = subprocess.run(args("--seconds", "0"), capture_output=True)
        assert busy.returncode == 2
        assert value("duty_cycle") == "50000"
        running.send_signal(signal.SIGTERM)
        assert running.wait(timeout=3) == 130
    assert value("enable") == "1" and value("duty_cycle") == "0"

    reset()
    with subprocess.Popen(args("--seconds", "60"), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as running:
        assert "HARDWARE PWM" in running.stdout.readline()
        (channel / "duty_cycle").unlink()
        running.send_signal(signal.SIGINT)
        assert running.wait(timeout=3) == 2
        assert "safe shutdown failed" in running.stderr.read()
print("PASS: PWM conversion, validation, ownership, concurrent lock, signals, and I/O failures")
