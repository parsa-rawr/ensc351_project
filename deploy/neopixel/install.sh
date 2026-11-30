#!/usr/bin/env bash
set -euo pipefail
if [[ $# != 1 || $EUID != 0 ]]; then
    echo "Usage from the repository: sudo $0 PATH_TO_ZEPHYR_ELF" >&2
    exit 2
fi
repo=$(cd -- "$(dirname -- "$0")/../.." && pwd)
sources=(
    "$1"
    "$repo/neopixel/publisher.py"
    "$repo/deploy/neopixel/remoteproc.py"
    "$repo/deploy/systemd/circuitcheck-neopixel.service"
    "$repo/deploy/systemd/circuitcheck-neopixel-r5.service"
)
destinations=(
    /lib/firmware/circuitcheck-neopixel-gpio-serial-pmu.elf
    /usr/local/libexec/circuitcheck/publisher.py
    /usr/local/libexec/circuitcheck/remoteproc.py
    /etc/systemd/system/circuitcheck-neopixel.service
    /etc/systemd/system/circuitcheck-neopixel-r5.service
)
if systemctl is-active --quiet circuitcheck-neopixel.service; then
    echo "Stop the NeoPixel service before staging a replacement." >&2
    exit 1
fi
for index in "${!sources[@]}"; do
    source_file=${sources[index]}
    destination=${destinations[index]}
    if [[ ! -f $source_file || ! -r $source_file ]]; then
        echo "Missing readable source file $source_file." >&2
        exit 1
    fi
    if [[ -e $destination || -L $destination ]] &&
        ! cmp -s -- "$source_file" "$destination"; then
        echo "Refusing to overwrite $destination. Back it up and move it aside first." >&2
        exit 1
    fi
done
for index in "${!sources[@]}"; do
    destination=${destinations[index]}
    if [[ ! -e $destination ]]; then
        install -D -m 0644 -- "${sources[index]}" "$destination"
    fi
done
if [[ ! -e /etc/circuitcheck/neopixel.env ]]; then
    install -D -m 0644 "$repo/deploy/neopixel/neopixel.env.example" /etc/circuitcheck/neopixel.env
fi
systemctl daemon-reload
echo "Files staged. Verify the GPIO and memory, then explicitly enable the service."
