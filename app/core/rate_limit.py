"""Very small in-memory limiter for failed login attempts.

It slows down password-guessing against a single account from a single client.
State lives in process memory, so it resets on restart and is not shared
between multiple server processes (documented limitation).
"""

from __future__ import annotations

import threading
import time
from collections import deque


class LoginAttemptLimiter:
    def __init__(self, max_attempts: int = 5, window_seconds: int = 600, max_keys: int = 10_000) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_keys = max_keys  # bounds memory when many different usernames are tried
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def key(client_ip: str | None, identifier: str) -> str:
        return f"{client_ip or 'unknown'}|{identifier.strip().lower()}"

    def _prune(self, attempts: deque[float], now: float) -> None:
        while attempts and now - attempts[0] > self.window_seconds:
            attempts.popleft()

    def _prune_all(self, now: float) -> None:
        for key in list(self._failures):
            self._prune(self._failures[key], now)
            if not self._failures[key]:
                del self._failures[key]

    def is_blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            attempts = self._failures.get(key)
            if not attempts:
                return False
            self._prune(attempts, now)
            return len(attempts) >= self.max_attempts

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            if key not in self._failures and len(self._failures) >= self.max_keys:
                self._prune_all(now)
                if len(self._failures) >= self.max_keys:  # still full: forget the stalest key
                    stalest = min(self._failures, key=lambda k: self._failures[k][-1])
                    del self._failures[stalest]
            attempts = self._failures.setdefault(key, deque())
            self._prune(attempts, now)
            attempts.append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


login_limiter = LoginAttemptLimiter()
