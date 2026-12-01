#!/usr/bin/env bash
# Local color test. Requires an approved bench window and verified LED wiring.
set -euo pipefail

if [[ $EUID != 0 || $# -lt 1 || $# -gt 2 || ( $# == 2 && $2 != --repeat ) ]]; then
    echo "Usage: sudo $0 PATH_TO_STANDALONE_ELF [--repeat]" >&2
    exit 2
fi

shopt -s nullglob
targets=()
for candidate in /sys/class/remoteproc/remoteproc*; do
    if [[ $(<"$candidate/name") == 79000000.r5f ]]; then
        targets+=("$candidate")
    fi
done
[[ ${#targets[@]} == 1 ]] || { echo "Cannot uniquely identify MCU R5." >&2; exit 1; }
core=${targets[0]}
[[ $(<"$core/state") == offline ]] || { echo "MCU R5 is occupied." >&2; exit 1; }
if systemctl is-active --quiet circuitcheck-neopixel.service; then
    echo "Stop the NeoPixel publisher before the standalone test." >&2
    exit 1
fi

gpioinfo | grep -F '"GPIO23"' | grep -E 'line[[:space:]]+7:.*unused[[:space:]]+input'
grep -E '408401c[[:space:]]+[[:xdigit:]]{7}7[[:space:]]' \
    /sys/kernel/debug/pinctrl/4084000.pinctrl-pinctrl-single/pins

old_firmware=$(<"$core/firmware")
name=circuitcheck-sk6812-standalone.elf
repeat=${2:-}
if [[ $repeat == --repeat ]]; then
    name=circuitcheck-sk6812-cycle.elf
fi
destination=/lib/firmware/$name
if [[ -e $destination || -L $destination ]]; then
    cmp -- "$1" "$destination" || {
        echo "Existing standalone image differs. Preserve it before replacing it." >&2
        exit 1
    }
else
    install -m 0644 -- "$1" "$destination"
fi

services=(circuit_controller.service hostapd@SoftAp0.service circuitcheck-audio.socket)
boot=$(</proc/sys/kernel/random/boot_id)
before=$(systemctl --no-pager show -p MainPID "${services[@]}")
cleanup() {
    local status=$?
    trap - EXIT
    if [[ $(<"$core/firmware") == "$name" ]]; then
        if [[ $(<"$core/state") == running ]]; then
            if [[ $repeat == --repeat ]]; then
                echo "MCU left running with $name for visual observation."
                exit "$status"
            fi
            printf 'stop\n' >"$core/state" || status=1
        fi
        if [[ $(<"$core/state") == offline ]]; then
            printf '%s\n' "$old_firmware" >"$core/firmware" || status=1
        else
            echo "MCU R5 did not return offline. No further firmware changes made." >&2
            status=1
        fi
    fi
    printf 'MCU after test: %s, %s\n' "$(<"$core/state")" "$(<"$core/firmware")"
    exit "$status"
}
trap cleanup EXIT

# Use the same loopback STATUS operation as the existing controller CLI.
python3 - <<'PY'
import json
import socket

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection:
    connection.settimeout(2)
    connection.connect(("127.0.0.1", 35100))
    connection.send(b"STATUS")
    status = json.loads(connection.recv(65535))
state = status["state"]
cleanup = status.get("cleanup_acknowledgements") or {}
if state != "IDLE" and (
    state not in ("COMPLETED", "FAILED", "ABORTED") or
    any(cleanup.get(board) != "confirmed" for board in ("board2", "board3"))
):
    raise SystemExit("Stop: diagnostic active or cleanup unconfirmed")
print(f"Controller preflight: {state}", flush=True)
PY
printf '%s\n' "$name" >"$core/firmware"
printf 'Starting %s, boot %s\n' "$name" "$boot"
logger -t circuitcheck-standalone "starting $name boot=$boot"
printf 'start\n' >"$core/state"
for second in 0 3 6 9 12; do
    [[ $(</proc/sys/kernel/random/boot_id) == "$boot" ]]
    printf 'Linux responsive at +%ss, MCU %s\n' "$second" "$(<"$core/state")"
    if (( second < 12 )); then sleep 3; fi
done
systemctl is-active "${services[@]}"
[[ $before == "$(systemctl --no-pager show -p MainPID "${services[@]}")" ]]
curl -fsS --max-time 3 -o /dev/null -w 'Dashboard HTTP %{http_code}\n' http://127.0.0.1:8080/api/state
if [[ $repeat == --repeat ]]; then
    # gpioinfo reports Linux's cached direction. Read only the verified
    # MCU GPIO0 bank direction register to see a change made by the R5.
    python3 - <<'PY'
import mmap
import os
import struct

address = 0x04201010
page = address - address % mmap.PAGESIZE
fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
try:
    with mmap.mmap(fd, mmap.PAGESIZE, access=mmap.ACCESS_READ, offset=page) as registers:
        direction, = struct.unpack_from("<I", registers, address - page)
finally:
    os.close(fd)
if direction & (1 << 7):
    raise SystemExit("MCU GPIO0 bit 7 is still an input")
print(f"MCU GPIO0 direction 0x{direction:08x}: bit 7 is output")
PY
    pad=$(awk '$5 == "408401c" {print $6}' \
        /sys/kernel/debug/pinctrl/4084000.pinctrl-pinctrl-single/pins)
    [[ $pad =~ ^[[:xdigit:]]{8}$ ]]
    (( (16#$pad & 0x0020000f) == 7 ))
    printf 'B5 pad %s: GPIO mode 7, transmitter enabled\n' "$pad"
fi
