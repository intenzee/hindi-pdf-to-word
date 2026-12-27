"""3 free PDFs a day. Counted per browser, with a looser cap per network, because in India
thousands of phones can share one address. Addresses are stored only as a hash that changes daily."""
import datetime as dt, hashlib, hmac, os, sqlite3, threading

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
FREE = int(os.getenv("FREE_PER_DAY", "3")); PER_NET = int(os.getenv("FREE_PER_NETWORK", "30"))


class Quota:
    def __init__(self, path, secret):
        self.secret = secret.encode(); self.lock = threading.Lock(); self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("create table if not exists used(day text, who text, n int not null, primary key(day, who))"); self.db.commit()

    def _keys(self, visitor, ip):
        day = dt.datetime.now(IST).date().isoformat(); h = lambda v: hmac.new(self.secret, f"{day}|{v}".encode(), hashlib.sha256).hexdigest()[:32]
        return day, h("v" + visitor), h("n" + ip)

    def _n(self, day, who):
        r = self.db.execute("select n from used where day=? and who=?", (day, who)).fetchone(); return r[0] if r else 0

    def left(self, visitor, ip):
        with self.lock:
            d, v, n = self._keys(visitor, ip); return max(0, min(FREE - self._n(d, v), PER_NET - self._n(d, n)))

    def take(self, visitor, ip):
        """Reserve one before converting; returns a ticket to give back if it fails, or None."""
        with self.lock:
            d, v, n = self._keys(visitor, ip)
            if self._n(d, v) >= FREE or self._n(d, n) >= PER_NET: return None
            for w in (v, n): self.db.execute("insert into used values(?,?,1) on conflict(day,who) do update set n=n+1", (d, w))
            self.db.execute("delete from used where day<?", ((dt.date.fromisoformat(d) - dt.timedelta(days=2)).isoformat(),)); self.db.commit()
            return d, v, n

    def give_back(self, ticket):
        with self.lock:
            for w in ticket[1:]: self.db.execute("update used set n=max(0,n-1) where day=? and who=?", (ticket[0], w))
            self.db.commit()
