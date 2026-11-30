#!/usr/bin/env python3
"""Standalone 8-pixel, 10% red/green/blue test; needs no controller or R5."""
import time

from publisher import SpiPixels, State, controller_status, render_pixel


def main():
    pixels = SpiPixels("/dev/spidev0.1")
    try:
        if controller_status()["state"] != "IDLE":
            raise RuntimeError("controller is not IDLE; refusing the SPI test")
        # Clear all eight RGBW pixels before applying any color.
        pixels.show(State.OFF, 0, 5)
        time.sleep(0.2)
        while True:
            for state in (State.RED, State.GREEN, State.BLUE):
                if controller_status()["state"] != "IDLE":
                    raise RuntimeError("controller left IDLE; stopping the SPI test")
                channels = render_pixel(state, 0, 0, 8, 5)
                if channels[3] != 0:
                    raise RuntimeError("primary color frame has nonzero white channel")
                print(f"{state.name.lower()} RGBW={channels}", flush=True)
                start = time.monotonic()
                while time.monotonic() - start < 2:
                    if controller_status()["state"] != "IDLE":
                        raise RuntimeError("controller left IDLE; stopping the SPI test")
                    pixels.show(state, 0, 5)
                    time.sleep(0.2)
    finally:
        pixels.show(State.OFF, 0, 5)
        pixels.close()


if __name__ == "__main__":
    main()
