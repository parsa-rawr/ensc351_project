#!/usr/bin/env bash
set -uo pipefail

section() { printf '\n== %s ==\n' "$1"; }

section 'Services'
for unit in circuit_controller.service hostapd@SoftAp0.service systemd-networkd.service; do
    state=$(systemctl is-active "$unit" 2>/dev/null) || state=inactive
    printf '%-34s %s\n' "$unit" "$state"
done

section 'SoftAp0 IPv4 address'
if command -v ip >/dev/null 2>&1; then
    ip -4 -brief address show dev SoftAp0 2>&1 || true
else
    printf 'ip command is unavailable\n'
fi

section 'UDP socket ownership (ports 35100 and 35101)'
if command -v ss >/dev/null 2>&1; then
    ss -lunp 2>&1 | grep -E ':(35100|35101)([[:space:]]|$)' || \
        printf 'No UDP sockets found on ports 35100 or 35101\n'
else
    printf 'ss command is unavailable\n'
fi

section 'Connected Wi-Fi stations'
if command -v iw >/dev/null 2>&1; then
    iw dev SoftAp0 station dump 2>&1 || true
else
    printf 'iw command is unavailable\n'
fi

section 'Controller STATUS (localhost UDP 35100)'
if command -v python3 >/dev/null 2>&1; then
    python3 - <<'PY'
import json
import socket
import sys

client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
client.settimeout(2.0)
try:
    client.sendto(b"STATUS", ("127.0.0.1", 35100))
    payload, _ = client.recvfrom(16384)
    print(json.dumps(json.loads(payload.decode("utf-8")), indent=2, sort_keys=True))
except (OSError, UnicodeError, json.JSONDecodeError) as error:
    print(f"STATUS query failed: {error}")
    sys.exit(1)
finally:
    client.close()
PY
else
    printf 'python3 is unavailable; STATUS query was skipped\n'
fi

section 'Recent controller and network errors (last 30 minutes)'
if command -v journalctl >/dev/null 2>&1; then
    journalctl --no-pager --since '-30 minutes' -p err \
        -u circuit_controller.service -u hostapd@SoftAp0.service \
        -u systemd-networkd.service 2>&1 || true
else
    printf 'journalctl command is unavailable\n'
fi

printf '\nThis report does not read or print the hostapd configuration or Wi-Fi passphrase.\n'
