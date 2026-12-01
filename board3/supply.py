"""Exclusive hardware supply control for the Board 3 station."""

import ctypes
import hashlib
import hmac
import json
import re
import secrets


class Supply:
    def __init__(self, library, channel, key, lock_file='/run/lock/circuitcheck-pwm-hat32.lock'):
        self.api = ctypes.CDLL(library, use_errno=True)
        self.api.Pwm_init.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_char_p, ctypes.c_char_p]
        self.api.Pwm_init.restype = ctypes.c_bool
        self.api.Pwm_setDutyCycle.argtypes = [ctypes.c_void_p, ctypes.c_double]
        self.api.Pwm_setDutyCycle.restype = ctypes.c_bool
        self.api.Pwm_cleanup.argtypes = [ctypes.c_void_p]
        self.api.Pwm_cleanup.restype = ctypes.c_bool
        self.channel = channel.encode()
        self.lock_file = lock_file.encode()
        self.key = key
        self.handle = ctypes.c_void_p()
        self.owner = None
        self.deadline = 0
        self.cents = 0
        self.revision = secrets.token_hex(16)
        self.failed = False

    def close(self):
        if not self.handle:
            return
        ok = self.api.Pwm_cleanup(self.handle)
        self.handle = ctypes.c_void_p()
        self.owner = None
        self.cents = 0
        self.revision = secrets.token_hex(16)
        self.failed = not ok

    def expire(self, now):
        if self.owner and now >= self.deadline:
            self.close()

    def acquire(self):
        if self.handle or self.failed:
            return False
        return self.api.Pwm_init(ctypes.byref(self.handle), self.channel, self.lock_file)

    def test_drive(self, cents, gate=None):
        return TestDrive(self, cents, gate)

    def packet(self, packet, busy, now):
        if len(packet) > 512:
            return None
        body, _, mac = packet.rpartition(b',')
        if not hmac.compare_digest(mac, self.sign(body)):
            return None
        try:
            _, nonce, command, revision, owner, cents = body.decode('ascii').split(',')
            cents = int(cents)
        except ValueError:
            return None
        if not re.fullmatch(r'[a-f0-9]{32}', nonce) or not re.fullmatch(r'[a-f0-9]{32}', owner):
            return None
        self.expire(now)
        error = None
        if command != 'STATUS':
            if revision != self.revision:
                error = 'Supply state changed. Check the output status.'
            elif self.failed:
                error = 'PWM shutdown failed. Verify the output locally.'
            elif self.handle and self.owner != owner:
                error = ('Another dashboard tab controls the supply.' if self.owner
                         else 'A circuit test owns Board 3.')
            elif command == 'OFF':
                self.close()
                self.revision = secrets.token_hex(16)
            elif command == 'SET' and 10 <= cents <= 330:
                if busy:
                    error = 'A circuit test owns Board 3.'
                else:
                    if not self.handle and not self.acquire():
                        error = 'Board 3 could not acquire the PWM channel.'
                    elif self.cents != cents and not self.api.Pwm_setDutyCycle(self.handle, cents / 330):
                        self.close()
                        error = 'Board 3 could not set PWM duty.'
                    else:
                        self.owner, self.cents = owner, cents
                        self.deadline = now + 6
                    self.revision = secrets.token_hex(16)
            else:
                error = 'Invalid supply command.'
        result = json.dumps(dict(nonce=nonce, revision=self.revision, enabled=bool(self.handle),
                                 owned=self.owner == owner, test_owned=bool(self.handle) and not self.owner,
                                 cents=self.cents, error=error,
                                 failed=self.failed), separators=(',', ':')).encode()
        return result + b',' + self.sign(result)

    def sign(self, body):
        return hmac.new(self.key, body, hashlib.sha256).hexdigest().encode()


class TestDrive:
    """Drive the filtered node, or power an independently switched optical LED."""

    def __init__(self, supply, cents, gate):
        self.supply, self.cents, self.gate = supply, cents, gate
        self.acquired = False

    def acquire(self):
        if not self.supply.acquire():
            raise OSError("could not acquire programmable PWM")
        self.acquired = True
        if self.gate is not None:
            self.gate.acquire()
            self.set_level(self.cents)

    def set_level(self, cents):
        if not self.supply.api.Pwm_setDutyCycle(self.supply.handle, cents / 330):
            raise OSError("could not set programmable PWM duty")
        self.supply.cents = cents

    def drive(self, high):
        if self.gate is not None:
            self.gate.drive(high)
        else:
            self.set_level(self.cents if high else 0)

    def release(self):
        if not self.acquired:
            return
        try:
            if self.gate is not None:
                self.gate.release()
        finally:
            self.supply.close()
            if self.supply.failed:
                raise OSError("programmable PWM cleanup failed")

    def baseline_volts(self):
        raise OSError("programmable RC requires a Board 2 baseline")
