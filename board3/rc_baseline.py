#!/usr/bin/env python3
"""Read the physical RC baseline on Board 2 for a Board 3 PREPARE."""

import argparse
import ipaddress
import math
import secrets
import socket
import struct

from rc_hardware import RcHardware


PORT = 35104
NONCE_BYTES = 16
MAX_AGE = 0.4
PROBE = b"RC_BASELINE?"
REPLY = b"RC_BASELINE!"
READ_ERROR = 0xFFFF


class RemoteBaseline:
    def __init__(self, connection):
        self.connection = connection
        self.reset()

    def reset(self):
        self.nonce = None
        self.sent_at = None

    def poll(self, now):
        # The connected UDP socket accepts replies only from Board 2's endpoint.
        for _ in range(8):
            try:
                packet = self.connection.recv(64)
            except BlockingIOError:
                break
            if self.nonce is None or now - self.sent_at >= MAX_AGE:
                continue
            prefix = REPLY + self.nonce
            if len(packet) != len(prefix) + 2 or not packet.startswith(prefix):
                continue
            self.reset()
            millivolts = struct.unpack("!H", packet[-2:])[0]
            if millivolts == READ_ERROR:
                raise OSError("Board 2 could not read its RC ADC")
            if millivolts <= 3300:
                return millivolts / 1000
        if self.nonce is None or now - self.sent_at >= MAX_AGE:
            nonce = secrets.token_bytes(NONCE_BYTES)
            try:
                self.connection.send(PROBE + nonce)
            except BlockingIOError:
                return None
            self.nonce, self.sent_at = nonce, now
        return None


def make_reply(packet, hardware):
    if len(packet) != len(PROBE) + NONCE_BYTES or not packet.startswith(PROBE):
        return None
    try:
        hardware.acquire()
        try:
            millivolts = math.ceil(hardware.baseline_volts() * 1000)
        finally:
            hardware.release()
    except OSError as exc:
        print(f"Board 2 RC baseline read failed: {exc}", flush=True)
        millivolts = READ_ERROR
    return REPLY + packet[len(PROBE):] + struct.pack("!H", millivolts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind-ip", required=True, type=ipaddress.IPv4Address)
    parser.add_argument("--board3-ip", required=True, type=ipaddress.IPv4Address)
    parser.add_argument("--rc-library", required=True)
    parser.add_argument("--adc-spi", required=True)
    parser.add_argument("--adc-channel", required=True, type=int, choices=range(8))
    parser.add_argument("--adc-reference-volts", type=float, default=3.3)
    args = parser.parse_args()
    if not 0 < args.adc_reference_volts <= 3.3:
        parser.error("ADC reference must be positive and at most 3.3 V")
    try:
        hardware = RcHardware(
            args.rc_library, None, args.adc_spi, args.adc_channel, args.adc_reference_volts
        )
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.bind((str(args.bind_ip), PORT))
            print(f"Board 2 RC baseline service listening on {args.bind_ip}:{PORT}", flush=True)
            while True:
                packet, source = udp.recvfrom(64)
                if source[0] != str(args.board3_ip):
                    continue
                reply = make_reply(packet, hardware)
                if reply is not None:
                    udp.sendto(reply, source)
    except KeyboardInterrupt:
        return
    except OSError as exc:
        parser.exit(1, f"Board 2 RC baseline service: {exc}\n")


if __name__ == "__main__":
    main()
