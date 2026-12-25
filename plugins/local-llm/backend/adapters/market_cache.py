from __future__ import annotations

import time

MARKET_CACHE_TTL = 300
_MAX_ENTRIES = 200


class MarketCacheAdapter:
    def __init__(self, ttl=MARKET_CACHE_TTL):
        self._ttl = ttl
        self._data = {}

    @property
    def raw(self):
        return self._data

    def get(self, key):
        hit = self._data.get(key)
        if hit and time.time() - hit[0] < self._ttl:
            return hit[1]
        return None

    def put(self, key, val):
        now = time.time()
        if len(self._data) > _MAX_ENTRIES:
            for k, (ts, _) in list(self._data.items()):
                if now - ts >= self._ttl:
                    del self._data[k]
        self._data[key] = (now, val)

    def clear(self):
        self._data.clear()
