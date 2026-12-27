"""3 free PDFs a day. Counted per browser, with a looser cap per network, because in India
thousands of phones can share one address. Addresses are stored only as a hash that changes daily."""
import datetime as dt, hashlib, hmac, os, re, sqlite3, threading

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

    def _sign(self, visitor, day, n): return hmac.new(self.secret, f"{day}|{visitor}|{n}".encode(), hashlib.sha256).hexdigest()[:24]

    def note(self, visitor, carried=""):
        """Today's count, signed, for the browser to carry: a host may run several copies of the site, each with its own table."""
        with self.lock: d, v, _ = self._keys(visitor, ""); n = max(self._n(d, v), self._told(visitor, d, carried)); return f"{n}.{self._sign(visitor, d, n)}"

    def _told(self, visitor, day, carried):
        m = re.fullmatch(r"(\d{1,4})\.([0-9a-f]{24})", carried or ""); return int(m[1]) if m and hmac.compare_digest(m[2], self._sign(visitor, day, int(m[1]))) else 0

    def left(self, visitor, ip, carried=""):
        with self.lock:
            d, v, n = self._keys(visitor, ip); return max(0, min(FREE - max(self._n(d, v), self._told(visitor, d, carried)), PER_NET - self._n(d, n)))

    def take(self, visitor, ip, carried=""):
        """Reserve one before converting; returns a ticket to give back if it fails, or None."""
        with self.lock:
            d, v, n = self._keys(visitor, ip)
            told = self._told(visitor, d, carried)
            if told > self._n(d, v): self.db.execute("insert into used values(?,?,?) on conflict(day,who) do update set n=excluded.n", (d, v, told)); self.db.commit()
            if self._n(d, v) >= FREE or self._n(d, n) >= PER_NET: return None
            for w in (v, n): self.db.execute("insert into used values(?,?,1) on conflict(day,who) do update set n=n+1", (d, w))
            self.db.execute("delete from used where day<?", ((dt.date.fromisoformat(d) - dt.timedelta(days=2)).isoformat(),)); self.db.commit()
            return d, v, n

    def give_back(self, ticket):
        with self.lock:
            for w in ticket[1:]: self.db.execute("update used set n=max(0,n-1) where day=? and who=?", (ticket[0], w))
            self.db.commit()
