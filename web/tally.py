"""Two totals shown on the site: visitors and documents converted. Kept in a small Redis store reached over
https, because the host runs several short-lived copies of the site. Nothing about a person or a file is kept.
Without a store, or when it is down, the site works as usual and shows no numbers."""
import json, threading, time, urllib.request

NAMES = ("visitors", "documents")


class Tally:
    def __init__(self, url, token, fresh=20):
        self.url, self.token, self.fresh = (url or "").rstrip("/"), token, fresh; self.lock = threading.Lock(); self.seen = self.at = None

    def _call(self, *commands):
        q = urllib.request.Request(self.url + "/pipeline", json.dumps(commands).encode(), {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        with urllib.request.urlopen(q, timeout=2) as r: return [x["result"] for x in json.load(r)]

    def get(self, add=None):
        """{visitors, documents}, after adding one to `add`; None when unknown"""
        if not (self.url and self.token): return None
        with self.lock:
            if not add and self.at and time.monotonic() - self.at < self.fresh: return self.seen
        try: got = self._call(*([["INCR", "total:" + add]] if add else []), ["MGET", *("total:" + n for n in NAMES)])[-1]; now = {n: int(v or 0) for n, v in zip(NAMES, got, strict=True)}
        except Exception: now = None  # a counter must never break a conversion
        with self.lock:
            if now or not add: self.seen, self.at = now or self.seen, time.monotonic()
            return self.seen
