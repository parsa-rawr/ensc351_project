#!/usr/bin/env python3
"""CircuitCheck Pro Board 3 UDP station for simulated or GPIO stimulus."""

import argparse
import ipaddress
import math
import os
import re
import secrets
import selectors
import signal
import socket
import time
from dataclasses import dataclass

from rc_hardware import RcHardware


BOARD1_PORT = 35101
BOARD3_PORT = 35103
RC_PHASE_SECONDS = 3
RC_PROBE_MAX_AGE = 0.4
RC_PROBE_INTERVAL = 0.2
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
    hardware: RcHardware | None = None
    started_at: float | None = None
    phase: str | None = None
    prepare_deadline: float | None = None
    baseline_mv: int | None = None
    probe_nonce: str | None = None
    probe_sent_at: float = -math.inf
    pwm_high: bool = False
    drive_cents: int = 0


class Station:
    def __init__(self, max_stimulus_seconds, hardware=None, baseline_limit=None,
                 rc_phase_seconds=RC_PHASE_SECONDS, remote_baseline=None, relay_baseline=False,
                 divider_hardware=None, fault_selector=None, pwm_hardware=None, supply=None,
                 supply_tests=()):
        self.max_stimulus_seconds = max_stimulus_seconds
        self.hardware_by_test = {"RC": hardware, "DIVIDER": divider_hardware, "PWM": pwm_hardware}
        self.physical = bool(supply_tests) or any(device is not None for device in self.hardware_by_test.values())
        self.fault_selector = fault_selector
        self.supply = supply
        self.supply_tests = frozenset(supply_tests)
        self.baseline_limit = baseline_limit
        self.rc_phase_seconds = rc_phase_seconds
        self.remote_baseline = remote_baseline
        self.relay_baseline = relay_baseline
        self.rc_report = None
        self.active = None
        self.retired = set()
        self.failed_cleanup = set()

    def log(self, message):
        mode = "PHYSICAL" if self.physical else "SIMULATED"
        print(f"{mode} Board 3: {message}", flush=True)

    def report_rc(self, test, phase):
        if test.test_type == "RC" and test.hardware is not None:
            millivolts = "-" if test.baseline_mv is None else test.baseline_mv
            self.rc_report = f"RC_STATE,{test.test_id},{phase},{millivolts}"

    def stop(self, reason):
        if self.active is None:
            return
        test = self.active
        test_id = test.test_id
        self.retired.add(test_id)
        self.active = None
        if self.remote_baseline is not None:
            self.remote_baseline.reset()
        if test.hardware is not None:
            try:
                try:
                    test.hardware.release()
                finally:
                    if self.fault_selector is not None and test.test_type != "PWM":
                        self.fault_selector.release()
            except OSError:
                self.failed_cleanup.add(test_id)
                self.report_rc(test, "cleanup_unconfirmed")
                raise
        if test_id in self.failed_cleanup:
            self.report_rc(test, "cleanup_unconfirmed")
        else:
            self.report_rc(test, "safe_idle")
            self.log(f"{test_id}: safe idle, outputs released ({reason})")

    def update(self, now):
        """Apply due transitions and return the next monotonic deadline."""
        test = self.active
        if test is None:
            return None
        if test.started_at is None:
            if test.prepare_deadline is not None and now >= test.prepare_deadline:
                self.stop("prepared test expired before START")
                return None
            return test.prepare_deadline
        expiry = test.started_at + self.max_stimulus_seconds
        if now >= expiry:
            self.stop("local stimulus timeout")
            return None
        if test.test_type == "PWM" and test.hardware is not None and test.fault != "NO_SIGNAL":
            frequency = 10 if test.fault == "WRONG_FREQ" else 20
            half_period = 0.5 / frequency
            # Derive the level from elapsed time so delayed wakeups skip missed edges.
            # START emits the first HIGH. Returning an absolute deadline avoids drift.
            edge = int((now - test.started_at) / half_period)
            high = edge % 2 == 0
            if high != test.pwm_high:
                test.hardware.drive(high)
                test.pwm_high = high
            return min(test.started_at + (edge + 1) * half_period, expiry)
        if test.test_type != "RC" or test.fault == "NO_SIGNAL":
            return expiry

        discharge = test.started_at + self.rc_phase_seconds
        finish = discharge + self.rc_phase_seconds
        if now >= finish:
            self.stop("RC sequence complete")
            return None
        if now >= discharge:
            if test.phase != "discharge":
                if test.hardware is not None:
                    test.hardware.drive(False)
                test.phase = "discharge"
                self.report_rc(test, "discharge")
                self.log(f"{test.test_id}: RC discharging")
            return min(finish, expiry)
        return min(discharge, expiry)

    def prepare(self, test_id, test_type, fault, now, drive_cents=0):
        if self.supply and (self.supply.owner or self.supply.failed):
            return f"ERROR,{test_id},power_supply_not_idle"
        if fault not in FAULTS_BY_TEST.get(test_type, ()):
            return f"ERROR,{test_id},invalid_type_or_fault"
        hardware = self.hardware_by_test.get(test_type)
        if drive_cents:
            if test_type not in self.supply_tests:
                return f"ERROR,{test_id},programmable_voltage_route_unavailable"
            hardware = self.supply.test_drive(0 if fault == "NO_SIGNAL" else drive_cents,
                                              hardware if test_type == "PWM" else None)
        if self.physical and (hardware is None or
                              (fault == "WRONG_VALUE" and self.fault_selector is None)):
            return f"ERROR,{test_id},unsupported_physical_configuration"
        if self.failed_cleanup:
            return f"ERROR,{test_id},previous_cleanup_unconfirmed"
        if test_id in self.retired:
            return f"ERROR,{test_id},test_already_ended"
        if self.active is not None:
            if self.active.test_id != test_id:
                return f"ERROR,{test_id},station_busy"
            if (self.active.test_type, self.active.fault, self.active.drive_cents) != (test_type, fault, drive_cents):
                return f"ERROR,{test_id},conflicting_prepare"
        else:
            self.active = Test(test_id, test_type, fault, hardware=hardware, drive_cents=drive_cents)
            if hardware is not None:
                self.active.prepare_deadline = now + self.max_stimulus_seconds
                hardware.acquire()
                if self.fault_selector is not None and test_type != "PWM":
                    self.fault_selector.acquire()
                    wrong_value = fault == "WRONG_VALUE"
                    if wrong_value:
                        self.fault_selector.drive(True)
                    path = "fault" if wrong_value else "nominal"
                    self.log(f"{test_id}: selected {path} resistor path")
                if test_type == "RC":
                    self.active.phase = "precondition"
                    self.report_rc(self.active, "baseline")
                else:
                    self.active.phase = "ready"
                    self.log(f"{test_id}: {test_type.lower()} ready, output LOW")
            elif test_type == "RC":
                self.log(f"{test_id}: RC preconditioned, baseline 0.00 V")
            if not self.physical:
                self.log(f"{test_id}: prepared {test_type} with fault {fault}")
        if self.active.phase == "precondition":
            if self.remote_baseline is not None or self.relay_baseline:
                return None
            if not self.confirm_baseline(hardware.baseline_volts()):
                return None
        return f"ACK,{test_id},PREPARE"

    def confirm_baseline(self, voltage):
        if voltage is None or not 0 <= voltage <= 3.6:
            return False
        self.active.baseline_mv = math.ceil(voltage * 1000)
        limit = self.baseline_limit
        if self.active.drive_cents:
            limit = min(limit, self.active.drive_cents / 2000)
        if voltage > limit:
            self.report_rc(self.active, "baseline")
            return False
        self.active.phase = "ready"
        self.report_rc(self.active, "ready")
        self.log(f"{self.active.test_id}: prepared RC, measured baseline {voltage:.3f} V")
        return True

    def poll_remote_prepare(self, now):
        if self.remote_baseline is None or self.active is None or self.active.phase != "precondition":
            return None
        if self.confirm_baseline(self.remote_baseline.poll(now)):
            return f"ACK,{self.active.test_id},PREPARE"
        return None

    def baseline_probe(self, now):
        test = self.active
        if not self.relay_baseline or test is None or test.phase != "precondition":
            return None
        interval = RC_PROBE_MAX_AGE if test.probe_nonce else RC_PROBE_INTERVAL
        if now - test.probe_sent_at < interval:
            return None
        test.probe_nonce = secrets.token_hex(8)
        test.probe_sent_at = now
        return f"RC_PROBE,{test.test_id},{test.probe_nonce}"

    def accept_baseline(self, test_id, nonce, value, now):
        test = self.active
        if (not self.relay_baseline or test is None or test.phase != "precondition"
                or test_id != test.test_id or nonce != test.probe_nonce
                or now - test.probe_sent_at >= RC_PROBE_MAX_AGE):
            return None
        if value in ("ADC_ERROR", "ADC_REQUIRED"):
            self.stop("Board 2 baseline unavailable")
            return f"ERROR,{test_id},board2_{value.lower()}"
        if not re.fullmatch(r"[0-9]{1,4}", value) or int(value) > 3600:
            return None
        test.probe_nonce = None
        millivolts = int(value)
        if self.confirm_baseline(millivolts / 1000):
            return f"ACK,{test_id},PREPARE"
        return None

    def start(self, test_id, test_type, now):
        test = self.active
        if test is None or test.test_id != test_id:
            reason = "test_already_ended" if test_id in self.retired else "not_prepared"
            return f"ERROR,{test_id},{reason}"
        if test.test_type != test_type:
            return f"ERROR,{test_id},conflicting_start"
        if test.phase == "precondition":
            return f"ERROR,{test_id},baseline_not_verified"
        if test.started_at is None:
            test.started_at = now
            if test.fault == "NO_SIGNAL":
                # PREPARE acquired the drive LOW. Hold it there for acquisition.
                self.report_rc(test, "no_signal")
                self.log(f"{test_id}: emitter disabled")
            elif test_type == "RC":
                if test.hardware is not None:
                    test.hardware.drive(True)
                test.phase = "charge"
                self.report_rc(test, "charge")
                if test.hardware is not None:
                    self.log(f"{test_id}: RC charging")
                else:
                    resistance = 10000 if test.fault == "WRONG_VALUE" else 50000
                    self.log(f"{test_id}: RC charging through {resistance} ohms")
            elif test_type == "PWM":
                frequency = 10 if test.fault == "WRONG_FREQ" else 20
                if test.hardware is not None:
                    test.hardware.drive(True)
                    test.pwm_high = True
                self.log(f"{test_id}: PWM at {frequency} Hz")
            elif test.hardware is not None:
                test.hardware.drive(True)
                self.log(f"{test_id}: divider output HIGH")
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
        if command == "RC_BASELINE" and len(fields) == 4:
            return self.accept_baseline(*fields[1:], now)
        drive_cents = 0
        if command == "PREPARE" and len(fields) == 5:
            setting = fields.pop()
            if not re.fullmatch(r'V[0-9]{2,3}', setting) or not 10 <= int(setting[1:]) <= 330:
                return None
            drive_cents = int(setting[1:])
        field_counts = {"PREPARE": 4, "START": 3, "ABORT": 2}
        if field_counts.get(command) != len(fields) or not TEST_ID.fullmatch(fields[1]):
            return None
        test_id = fields[1]
        if command == "PREPARE":
            return self.prepare(test_id, fields[2], fields[3], now, drive_cents)
        if command == "START":
            return self.start(test_id, fields[2], now)
        if self.active is not None and self.active.test_id == test_id:
            self.stop("ABORT")
        self.retired.add(test_id)
        if test_id in self.failed_cleanup:
            return f"ERROR,{test_id},cleanup_unconfirmed"
        return f"ACK,{test_id},ABORT"


def serve(board1_ip, bind_ip, max_stimulus_seconds, station=None):
    if station is None:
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
        sent_report = None

        def send_reply(reply, destination=controller):
            try:
                udp.sendto(reply.encode("utf-8"), destination)
            except OSError as exc:
                station.log(f"could not send UDP reply: {exc}")

        def send_report(repeat=False):
            nonlocal sent_report
            report = station.rc_report
            if report is not None and (repeat or report != sent_report):
                send_reply(report)
                sent_report = report

        def hardware_error(test_id, exc):
            try:
                station.stop("hardware error")
            except OSError as cleanup_error:
                station.log(f"{test_id}: cleanup failed: {cleanup_error}")
            station.log(f"{test_id}: hardware error: {exc}")
            send_report()
            send_reply(f"ERROR,{test_id},hardware_io")

        def update(now):
            if station.supply:
                station.supply.expire(now)
            test_id = station.active.test_id if station.active else None
            try:
                deadline = station.update(now)
                send_report()
                probe = station.baseline_probe(now)
                if probe is not None:
                    send_reply(probe)
                reply = station.poll_remote_prepare(now)
                if reply is not None:
                    send_report()
                    send_reply(reply)
                return deadline
            except OSError as exc:
                hardware_error(test_id, exc)
                return None

        try:
            while not stopping:
                now = time.monotonic()
                deadline = update(now)
                timeout = 0.1 if deadline is None else min(0.1, max(0, deadline - now))
                if not selector.select(timeout) or stopping:
                    continue
                try:
                    packet, source = udp.recvfrom(65535)
                except BlockingIOError:
                    continue
                now = time.monotonic()
                update(now)
                if station.supply and source[0] == board1_ip and packet.startswith(b'SUPPLY,'):
                    response = station.supply.packet(packet, station.active is not None or
                                                     bool(station.failed_cleanup), now)
                    if response is not None:
                        try:
                            udp.sendto(response, source)
                        except OSError as exc:
                            station.log(f"could not send supply reply: {exc}")
                    continue
                if source != controller:
                    continue
                try:
                    reply = station.receive(packet, now)
                except OSError as exc:
                    test_id = packet.split(b",", 2)[1].decode("ascii")
                    hardware_error(test_id, exc)
                    continue
                send_report(repeat=bool(reply and reply.startswith("PONG,")))
                if reply is not None:
                    send_reply(reply, source)
        finally:
            if station.supply:
                station.supply.close()
            station.stop("station exiting")
            send_report()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board1-ip", type=ipaddress.IPv4Address, default="127.0.0.1")
    parser.add_argument("--bind-ip", type=ipaddress.IPv4Address, default="0.0.0.0")
    parser.add_argument("--max-stimulus-seconds", type=float, default=8)
    parser.add_argument("--rc-phase-seconds", type=float, default=RC_PHASE_SECONDS)
    parser.add_argument("--rc-library", help="built libboard3_rc_io.so for physical stimulus")
    parser.add_argument("--drive-line", help="confirmed GPIO line name for the RC resistor input")
    parser.add_argument("--divider-drive-line", help="confirmed GPIO line name for the top of the divider")
    parser.add_argument("--pwm-drive-line", help="GPIO output for optical PWM (assigned GPIO25, physical pin 22)")
    parser.add_argument("--supply-channel", help="exported hardware PWM channel for the voltage supply")
    parser.add_argument("--supply-tests", default="", help="physically wired routes, e.g. DIVIDER,RC,PWM")
    parser.add_argument("--supply-library", default="/opt/circuitcheck-board3/libhardware_pwm.so")
    parser.add_argument("--fault-select-line", help="GPIO for the resistor switch (LOW nominal, HIGH fault)")
    parser.add_argument("--adc-spi", help="local MCP3208 SPI device")
    parser.add_argument("--adc-channel", type=int, choices=range(8))
    parser.add_argument("--board2-baseline-ip", type=ipaddress.IPv4Address, help="use Board 2's physical RC baseline service")
    parser.add_argument("--controller-baseline", action="store_true", help="get Board 2's RC baseline through Board 1")
    parser.add_argument("--adc-reference-volts", type=float, default=3.3)
    parser.add_argument("--baseline-limit-volts", type=float)
    parser.add_argument("--bench-rc", action="store_true", help="run one supervised RC waveform locally and exit")
    args = parser.parse_args()
    supply_tests = args.supply_tests.split(",") if args.supply_tests else []
    if any(test not in FAULTS_BY_TEST for test in supply_tests) or (supply_tests and not args.supply_channel):
        parser.error("--supply-tests requires an exported PWM channel and valid test names")
    if "PWM" in supply_tests and not args.pwm_drive_line:
        parser.error("programmable PWM requires a separate optical switch GPIO")
    if "RC" in supply_tests and not (args.board2_baseline_ip or args.controller_baseline):
        parser.error("programmable RC requires a Board 2 baseline")
    supply = None
    if args.supply_channel:
        key = os.environ.get("BOARD3_SUPPLY_KEY", "")
        if not re.fullmatch(r"[a-fA-F0-9]{64}", key):
            parser.error("BOARD3_SUPPLY_KEY must contain 64 hex characters")
        if args.bench_rc:
            parser.error("run the supply service separately from --bench-rc")
        from supply import Supply

        supply = Supply(args.supply_library, args.supply_channel, bytes.fromhex(key))
    if not math.isfinite(args.max_stimulus_seconds) or args.max_stimulus_seconds <= 0:
        parser.error("--max-stimulus-seconds must be finite and positive")
    if not math.isfinite(args.rc_phase_seconds) or args.rc_phase_seconds <= 0:
        parser.error("--rc-phase-seconds must be finite and positive")
    hardware = divider_hardware = fault_selector = pwm_hardware = None
    local_adc = (args.adc_spi, args.adc_channel)
    baseline_settings = (*local_adc, args.baseline_limit_volts, args.board2_baseline_ip)
    remote_baseline_selected = args.controller_baseline or args.board2_baseline_ip is not None
    if args.bench_rc and not (args.rc_library and args.drive_line):
        parser.error("--bench-rc requires --rc-library and --drive-line")
    if args.divider_drive_line and (args.bench_rc or args.divider_drive_line == args.drive_line):
        parser.error("use a separate divider line from RC and run --bench-rc separately")
    if args.pwm_drive_line and (args.bench_rc or args.pwm_drive_line in
                               (args.drive_line, args.divider_drive_line, args.fault_select_line)):
        parser.error("PWM requires a separate GPIO from RC, divider, and the resistor selector")
    if args.fault_select_line and (args.bench_rc or not args.rc_library
                                  or args.fault_select_line in (args.drive_line, args.divider_drive_line)):
        parser.error("--fault-select-line requires physical station mode and a separate GPIO")
    if args.rc_library and not (args.drive_line or args.divider_drive_line or args.pwm_drive_line):
        parser.error("physical stimulus requires an RC, divider, or PWM drive line")
    if (args.drive_line or args.divider_drive_line or args.pwm_drive_line) and not args.rc_library:
        parser.error("GPIO drive settings require --rc-library")
    if args.rc_library and args.max_stimulus_seconds > 8:
        parser.error("physical stimulus requires a watchdog limit of at most 8 seconds")
    if args.drive_line:
        if args.bench_rc:
            if args.controller_baseline or any(value is not None for value in baseline_settings):
                parser.error("--bench-rc uses external monitoring instead of automatic baseline options")
        else:
            if args.baseline_limit_volts is None or not 0 < args.baseline_limit_volts < args.adc_reference_volts <= 3.3:
                parser.error("baseline must be positive and below the ADC reference, which must be at most 3.3 V")
            if args.controller_baseline and args.board2_baseline_ip is not None:
                parser.error("choose either Board 1 relay or direct Board 2 baseline")
            if not remote_baseline_selected:
                if any(value is None for value in local_adc):
                    parser.error("provide --controller-baseline, --board2-baseline-ip, or a local ADC")
            elif any(value is not None for value in local_adc):
                parser.error("choose either Board 2 or a local ADC for the baseline")
        if not 2 * args.rc_phase_seconds < args.max_stimulus_seconds:
            parser.error("physical RC requires both phases to fit within the watchdog limit")
    elif args.controller_baseline or any(value is not None for value in baseline_settings):
        parser.error("RC baseline settings require --drive-line")
    try:
        if args.drive_line:
            hardware = RcHardware(
                args.rc_library, args.drive_line, args.adc_spi, args.adc_channel or 0, args.adc_reference_volts
            )
        if args.divider_drive_line:
            divider_hardware = RcHardware(args.rc_library, args.divider_drive_line, None, 0, 3.3)
        if args.fault_select_line:
            fault_selector = RcHardware(args.rc_library, args.fault_select_line, None, 0, 3.3)
        if args.pwm_drive_line:
            pwm_hardware = RcHardware(args.rc_library, args.pwm_drive_line, None, 0, 3.3)
    except OSError as exc:
        parser.error(str(exc))
    if args.bench_rc:
        from rc_hardware import bench_rc

        bench_rc(hardware, args.rc_phase_seconds)
        return
    def run_station(remote_baseline=None):
        station = Station(
            args.max_stimulus_seconds, hardware, args.baseline_limit_volts,
            args.rc_phase_seconds, remote_baseline, relay_baseline=args.controller_baseline,
            divider_hardware=divider_hardware, fault_selector=fault_selector, pwm_hardware=pwm_hardware,
            supply=supply, supply_tests=supply_tests,
        )
        serve(str(args.board1_ip), str(args.bind_ip), args.max_stimulus_seconds, station)

    if args.board2_baseline_ip is None:
        run_station()
    else:
        from rc_baseline import PORT, RemoteBaseline

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
            connection.bind((str(args.bind_ip), 0))
            connection.connect((str(args.board2_baseline_ip), PORT))
            connection.setblocking(False)
            run_station(RemoteBaseline(connection))


if __name__ == "__main__":
    main()
