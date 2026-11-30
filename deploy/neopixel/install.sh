#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 1 || $EUID != 0 ]]; then
    echo "Usage from the repository: sudo $0 PATH_TO_ZEPHYR_ELF" >&2
    exit 2
fi
repo=$(cd -- "$(dirname -- "$0")/../.." && pwd)
firmware=/lib/firmware/circuitcheck-neopixel-mcu-r5.elf
unit=/etc/systemd/system/circuitcheck-neopixel.service
if systemctl is-active --quiet circuitcheck-neopixel.service; then
    echo "Stop the NeoPixel service before staging a replacement." >&2
    exit 1
fi
for pair in "$firmware" "$unit"; do
    if [[ -e $pair || -L $pair ]]; then
        if [[ $pair == "$firmware" ]]; then
            source_file=$1
        else
            source_file=$repo/deploy/systemd/circuitcheck-neopixel.service
        fi
        if ! cmp -s -- "$source_file" "$pair"; then
            echo "Refusing to overwrite $pair. Back it up and move it aside first." >&2
            exit 1
        fi
    fi
done
if [[ ! -e $firmware ]]; then install -m 0644 -- "$1" "$firmware"; fi
install -D -m 0644 "$repo/neopixel/publisher.py" /usr/local/libexec/circuitcheck/publisher.py
install -D -m 0644 "$repo/deploy/neopixel/remoteproc.py" /usr/local/libexec/circuitcheck/remoteproc.py
if [[ ! -e /etc/circuitcheck/neopixel.env ]]; then
    install -D -m 0644 "$repo/deploy/neopixel/neopixel.env.example" /etc/circuitcheck/neopixel.env
fi
if [[ ! -e $unit ]]; then
    install -m 0644 "$repo/deploy/systemd/circuitcheck-neopixel.service" "$unit"
fi
systemctl daemon-reload
echo "Files staged. Verify the GPIO and memory, then explicitly enable the service."
