"""The unlock PIN: hashing, checking, and matching typed keys while locked.

Only a salted scrypt hash is ever stored. Typed keys are never logged.
"""

import hashlib
import hmac
import logging
import secrets
import time
from typing import Callable

from evdev import ecodes as e

log = logging.getLogger(__name__)

MIN_LENGTH = 4
MAX_LENGTH = 12
FREE_ATTEMPTS = 3
FIRST_DELAY = 5.0
MAX_DELAY = 60.0

_SCRYPT = {"n": 2**15, "r": 8, "p": 1}
_MAXMEM = 64 * 1024 * 1024

DIGITS = {
    **{getattr(e, f"KEY_{d}"): str(d) for d in range(10)},
    **{getattr(e, f"KEY_KP{d}"): str(d) for d in range(10)},
}
ENTER = {e.KEY_ENTER, e.KEY_KPENTER}
PIN_KEYS = set(DIGITS) | ENTER | {e.KEY_BACKSPACE, e.KEY_ESC}


def is_pin_key(code: int) -> bool:
    """True for a key used to type a PIN: digits, Enter, Backspace, Esc."""
    return code in PIN_KEYS


class PinError(ValueError):
    pass


def validate(pin: str) -> None:
    if not pin.isascii() or not pin.isdigit():
        raise PinError("the PIN must be digits only")
    if not MIN_LENGTH <= len(pin) <= MAX_LENGTH:
        raise PinError(f"the PIN must be {MIN_LENGTH} to {MAX_LENGTH} digits")


def hash_pin(pin: str) -> str:
    validate(pin)
    salt = secrets.token_bytes(16)
    digest = _scrypt(pin, salt, **_SCRYPT)
    p = _SCRYPT
    return f"scrypt${p['n']}${p['r']}${p['p']}${salt.hex()}${digest.hex()}"


def verify(pin: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        actual = _scrypt(pin, bytes.fromhex(salt), n=int(n), r=int(r), p=int(p))
    except ValueError:
        return False
    return hmac.compare_digest(actual, bytes.fromhex(digest))


def is_valid_hash(stored: str) -> bool:
    parts = stored.split("$")
    return len(parts) == 6 and parts[0] == "scrypt"


def _scrypt(pin: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(pin.encode(), salt=salt, n=n, r=r, p=p, maxmem=_MAXMEM, dklen=32)


class PinMatcher:
    """Turns swallowed key-down events into unlock attempts.

    Calls on_match() once the right PIN is followed by Enter. Wrong attempts
    beyond FREE_ATTEMPTS make the next attempt wait, doubling up to MAX_DELAY.
    """

    def __init__(
        self,
        stored_hash: str,
        on_match: Callable[[], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._hash = stored_hash
        self._on_match = on_match
        self._clock = clock
        self._typed: list[str] = []
        self.wrong = 0
        self._blocked_until = 0.0

    @property
    def waiting(self) -> bool:
        """True while wrong tries make the next one wait."""
        return self._clock() < self._blocked_until

    def key_down(self, code: int) -> None:
        if code in DIGITS:
            if len(self._typed) < MAX_LENGTH * 2:
                self._typed.append(DIGITS[code])
        elif code == e.KEY_BACKSPACE:
            if self._typed:
                self._typed.pop()
        elif code == e.KEY_ESC:
            self._typed.clear()
        elif code in ENTER:
            self._attempt()
        # any other key is ignored and doesn't clear what was typed

    def _attempt(self) -> None:
        typed, self._typed = "".join(self._typed), []
        if not typed:
            return
        now = self._clock()
        if now < self._blocked_until:
            log.info("unlock attempt ignored, %.0f s left to wait", self._blocked_until - now)
            return
        if verify(typed, self._hash):
            log.info("correct PIN entered")
            self._on_match()
            return
        self.wrong += 1
        if self.wrong >= FREE_ATTEMPTS:
            delay = min(MAX_DELAY, FIRST_DELAY * 2 ** (self.wrong - FREE_ATTEMPTS))
            self._blocked_until = now + delay
            log.warning("wrong PIN (%d wrong so far), next try in %.0f s", self.wrong, delay)
        else:
            log.warning("wrong PIN (%d wrong so far)", self.wrong)
