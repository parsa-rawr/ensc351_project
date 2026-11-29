"""Physical RC drive and baseline measurement through the existing C HAL."""

import ctypes
import os
import signal
import time
from pathlib import Path


class RcHardware:
    def __init__(self, library, drive_line, spi_device, channel, reference_volts):
        self.library = ctypes.CDLL(str(Path(library).resolve()), use_errno=True)
        self.drive_line = os.fsencode(drive_line) if drive_line is not None else None
        self.spi_device = os.fsencode(spi_device) if spi_device is not None else None
        self.channel = channel
        self.reference_volts = reference_volts
        self.handle = None

        self.library.Board3_open.argtypes = (
            ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint, ctypes.c_double,
        )
        self.library.Board3_open.restype = ctypes.c_void_p
        self.library.Board3_drive.argtypes = (ctypes.c_void_p, ctypes.c_bool)
        self.library.Board3_drive.restype = ctypes.c_bool
        self.library.Board3_read.argtypes = (
            ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_uint16),
        )
        self.library.Board3_read.restype = ctypes.c_bool
        self.library.Board3_close.argtypes = (ctypes.c_void_p,)
        self.library.Board3_close.restype = ctypes.c_bool

    @staticmethod
    def check(result, operation):
        if not result:
            errno = ctypes.get_errno()
            raise OSError(errno, f"{operation}: {os.strerror(errno)}")

    def acquire(self):
        # The HAL requests the GPIO output with an initial LOW level.
        self.handle = self.library.Board3_open(
            self.drive_line, self.spi_device, self.channel, self.reference_volts
        )
        self.check(self.handle, "open RC hardware")

    def drive(self, high):
        self.check(self.library.Board3_drive(self.handle, high), "set RC GPIO")

    def baseline_volts(self):
        raw = ctypes.c_uint16()
        self.check(self.library.Board3_read(self.handle, self.channel, ctypes.byref(raw)), "read RC baseline")
        return raw.value * self.reference_volts / 4096

    def release(self):
        if self.handle is not None:
            handle, self.handle = self.handle, None
            self.check(self.library.Board3_close(handle), "drive LOW and release RC GPIO")


def bench_rc(hardware, phase_seconds):
    """Drive one waveform while someone verifies the circuit locally."""
    def interrupt(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    try:
        hardware.acquire()
        print("GPIO is LOW. Check the capacitor baseline on Board 2 or a meter.", flush=True)
        if input("When the baseline is confirmed and measurement is ready, type START: ") != "START":
            return
        print(f"Charging for {phase_seconds:g} seconds, then discharging.", flush=True)
        hardware.drive(True)
        try:
            time.sleep(phase_seconds)
        finally:
            hardware.drive(False)
        time.sleep(phase_seconds)
    finally:
        hardware.release()
