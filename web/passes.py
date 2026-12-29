"""Passes bought by UPI, straight to the owner's account: no gateway and no fee, so a person checks each payment.
The buyer pays, types the 12-digit UPI reference and can work at once; the owner then confirms it on /owner.
Kept in the same small store as the totals: the reference, dates and state of each pass. No name, phone or file."""
import datetime as dt, json, os, re, secrets, time, urllib.parse

UPI, PAYEE, CONTACT = (os.getenv(k, "").strip() for k in ("UPI_ID", "UPI_NAME", "PAY_CONTACT"))
PRICE, DAYS, PER_DAY = (int(os.getenv(k, d)) for k, d in (("PASS_PRICE", "49"), ("PASS_DAYS", "30"), ("PASS_PER_DAY", "50")))
TRIAL, KEEP = 86400, 86400 * 400  # until the owner confirms, a pass works for one day


def link(ref): return "upi://pay?" + urllib.parse.urlencode(dict(pa=UPI, pn=PAYEE, am=f"{PRICE}.00", cu="INR", tn="Hindi PDF " + ref), quote_via=urllib.parse.quote)


def qr(ref):
    import segno
    return segno.make(link(ref), error="m").svg_inline(scale=5, border=2, dark="#10231f", light="#fff", omitsize=True)


class Passes:
    def __init__(self, call): self.call = call  # call(*commands) -> results, as in tally.py

    def _get(self, code):
        if not re.fullmatch("[0-9a-f]{16}", code or ""): return None
        r = self.call(["GET", "pass:" + code])[0]; return json.loads(r) if r else None

    def _put(self, code, p): self.call(["SET", "pass:" + code, json.dumps(p), "EX", KEEP])

    def claim(self, utr, ref):
        """A new pass for a payment reference, or None when that reference was used before"""
        code = secrets.token_hex(8); now = int(time.time())
        if self.call(["SET", "utr:" + utr, code, "NX", "EX", KEEP])[0] != "OK": return None
        self._put(code, dict(utr=utr, ref=ref, state="new", made=now, until=now + TRIAL, price=PRICE)); self.call(["ZADD", "orders", now, code]); return code

    def state(self, code):
        p = self._get(code)
        if not p: return None
        return dict(state="ended" if p["state"] == "refused" or p["until"] < time.time() else p["state"], until=p["until"])

    def take(self, code, day):
        """How many are left today after using one; None when the pass does not work or is used up"""
        s = self.state(code)
        if not s or s["state"] == "ended": return None
        key = f"used:{code}:{day}"; n = self.call(["INCR", key], ["EXPIRE", key, 2 * 86400])[0]
        if n > PER_DAY: self.call(["DECR", key]); return None
        return PER_DAY - n

    def give_back(self, code, day): self.call(["DECR", f"used:{code}:{day}"])

    def left(self, code, day):
        s = self.state(code)
        return max(0, PER_DAY - int(self.call(["GET", f"used:{code}:{day}"])[0] or 0)) if s and s["state"] != "ended" else None

    def orders(self):
        codes = self.call(["ZREVRANGE", "orders", 0, 99])[0]
        return [dict(json.loads(r), code=c) for c, r in zip(codes, self.call(["MGET", *("pass:" + c for c in codes)])[0]) if r] if codes else []

    def decide(self, code, ok):
        p = self._get(code)
        if not p: return False
        p["state"] = "paid" if ok else "refused"; p["until"] = p["made"] + DAYS * 86400 if ok else 0; self._put(code, p); return True


def day(): return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date().isoformat()
