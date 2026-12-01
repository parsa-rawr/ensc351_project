#!/usr/bin/env python3
"""Recover the Board 1 access point when both remotes stop responding between tests."""

import json
from pathlib import Path
import re
import socket
import subprocess
import time


INTERFACE = "SoftAp0"
NETWORK = Path("/etc/systemd/network/SoftAp0.network")
STATE = Path("/run/circuitcheck-softap-watchdog/state.json")
FAILURES_BEFORE_RESTART = 3
RESTART_COOLDOWN = 60


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=15)


def controller_inactive_and_disconnected():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
            connection.settimeout(0.5)
            connection.connect(("127.0.0.1", 35100))
            connection.send(b"STATUS")
            status = json.loads(connection.recv(65535))
        if status["board2_connected"] is not False or status["board3_connected"] is not False:
            return False
        if status["state"] == "IDLE":
            return status["current_test_id"] is None
        # The controller retains the cleanup warning on a finished test.
        # Restoring a dead Wi-Fi link lets the operator reach the remote again.
        return status["state"] in ("COMPLETED", "FAILED", "ABORTED")
    except (OSError, ValueError, TypeError, KeyError):
        return False


def remote_leases():
    result = {}
    for section in NETWORK.read_text().split("[DHCPServerStaticLease]")[1:]:
        mac = re.search(r"(?im)^MACAddress=([0-9a-f:]{17})$", section)
        address = re.search(r"(?m)^Address=(192\.168\.50\.[23])$", section)
        if mac and address:
            result[address[1]] = mac[1].lower()
    return result


def stalled():
    remotes = remote_leases()
    if len(remotes) != 2 or not controller_inactive_and_disconnected():
        return False
    associated = False
    for mac in remotes.values():
        station = run("hostapd_cli", "-i", INTERFACE, "sta", mac)
        if station.returncode == 0 and "[AUTHORIZED]" in station.stdout:
            associated = True
            break
    if not associated:
        return False
    for address in remotes:
        if run("ping", "-n", "-c", "1", "-W", "1", "-I", INTERFACE, address).returncode != 1:
            return False
    # A reachable laptop can still be using the AP while the diagnostic boards
    # are off. Only act when the wireless data path has no recently reachable peer.
    neighbors = run("ip", "neigh", "show", "dev", INTERFACE)
    return neighbors.returncode == 0 and "REACHABLE" not in neighbors.stdout.split()


def main():
    previous = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = time.monotonic()
    last_restart = previous.get("last_restart", -RESTART_COOLDOWN)
    failures = previous.get("failures", 0) + 1 if stalled() else 0
    restart = (failures >= FAILURES_BEFORE_RESTART
               and now - last_restart >= RESTART_COOLDOWN
               and controller_inactive_and_disconnected())
    if restart:
        failures, last_restart = 0, now
    pending = STATE.with_suffix(".tmp")
    pending.write_text(json.dumps({"failures": failures, "last_restart": last_restart}))
    pending.replace(STATE)
    if restart:
        print("Both remote links repeatedly failed to reply. Restarting Wi-Fi between tests.",
              flush=True)
        subprocess.run(["systemctl", "restart", "hostapd@SoftAp0.service"], check=True, timeout=20)
        subprocess.run(["networkctl", "reconfigure", INTERFACE], check=True, timeout=10)


if __name__ == "__main__":
    main()
