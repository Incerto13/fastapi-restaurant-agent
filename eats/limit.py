"""Per-visitor rate limits, so one visitor can't spend the whole day's AI quota."""

import time

from fastapi import Request


class Limiter:
    """A token bucket per client IP: `burst` questions at once, then one more
    every `every` seconds."""

    def __init__(self, every: float, burst: int, clock=time.monotonic):
        self.every = every
        self.burst = burst
        self.clock = clock
        self.buckets: dict[str, tuple[float, float]] = {}  # ip -> (tokens, last seen)

    def allow(self, ip: str) -> bool:
        now = self.clock()
        tokens, last = self.buckets.get(ip, (self.burst, now))
        tokens = min(self.burst, tokens + (now - last) / self.every)
        if tokens < 1:
            self.buckets[ip] = (tokens, now)
            return False
        self.buckets[ip] = (tokens - 1, now)
        return True


def client_ip(request: Request) -> str:
    """The visitor's IP. Behind CloudFront and Traefik, request.client is
    Traefik, so read the header CloudFront sets: "198.51.100.7:46532", or
    "2001:db8::1:46532" for IPv6 (no brackets, so split on the last colon)."""
    viewer = request.headers.get("cloudfront-viewer-address")
    if viewer and ":" in viewer:
        return viewer.rsplit(":", 1)[0]
    return request.client.host if request.client else "unknown"
