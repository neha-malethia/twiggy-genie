"""Password hashing and the single-process rate limiter. Several workers would need a shared limiter."""
import hashlib
import hmac
import secrets
from collections import deque
from threading import Lock
from time import monotonic


def hash_password(password, salt=None):
    """Return "salt:scrypt digest" in hex. The password itself is never stored."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return salt.hex() + ':' + digest.hex()


def verify_password(password, stored):
    """Check a password. With no stored hash the same work is done, so timing does not reveal which accounts exist."""
    salt = bytes.fromhex(stored.partition(':')[0]) if stored else bytes(16)
    actual = hash_password(password, salt)
    return stored is not None and hmac.compare_digest(actual, stored)


class RateLimiter:
    def __init__(self, max_keys=10000):
        self.entries = {}
        self.lock = Lock()
        self.max_keys = max_keys

    def allow(self, key, limit, window=60, now=None):
        now = monotonic() if now is None else now
        with self.lock:
            if key not in self.entries and len(self.entries) >= self.max_keys:
                stale = [k for k, events in self.entries.items() if not events or events[-1] <= now - window]
                for item in stale:
                    del self.entries[item]
                if len(self.entries) >= self.max_keys:
                    return False
            events = self.entries.setdefault(key, deque())
            while events and events[0] <= now - window:
                events.popleft()
            if len(events) >= limit:
                return False
            events.append(now)
            return True
