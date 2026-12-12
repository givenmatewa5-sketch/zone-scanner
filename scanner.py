"""Zone scanner: order block + 61.8-78.6% fib zone + FVG, with higher timeframe trend.
Runs on GitHub Actions every 15 minutes and sends new setups to Telegram."""
import json, os, sys, time, urllib.parse, urllib.request

KEY = os.environ.get("TWELVE_KEY", "")
TG_TOKEN = os.environ.get("TG_TOKEN", "")
TG_CHAT = os.environ.get("TG_CHAT", "")

PAIRS = ["BTC/USD", "XAU/USD", "JP225"]   # edit this list
TFS = ["15min", "1h"]                      # 5min, 15min, 1h, 4h
USE_TREND = True                           # only signal with the higher timeframe trend
HTF = {"5min": "15min", "15min": "1h", "1h": "4h", "4h": "1day"}
LBL = {"5min": "M5", "15min": "M15", "1h": "H1", "4h": "H4", "1day": "D1"}
STATE_FILE = "seen.json"

_cache, _last = {}, [0.0]

def candles(sym, tf):
    k = (sym, tf)
    if k in _cache:
        return _cache[k]
    wait = _last[0] + 7.6 - time.time()      # free key: 8 requests a minute
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    q = urllib.parse.urlencode({"symbol": sym, "interval": tf, "outputsize": 200, "apikey": KEY})
    with urllib.request.urlopen("https://api.twelvedata.com/time_series?" + q, timeout=30) as r:
        d = json.load(r)
    if d.get("status") == "error":
        raise RuntimeError(d.get("message", "data error"))
    c = [dict(o=float(v["open"]), h=float(v["high"]), l=float(v["low"]), cl=float(v["close"]))
         for v in reversed(d["values"])]
    _cache[k] = c
    return c

def ema(v, p):
    k = 2 / (p + 1); e = v[0]
    for x in v[1:]:
        e = x * k + e * (1 - k)
    return e

def trend(c):
    cl = [x["cl"] for x in c]
    e20, e50, last = ema(cl, 20), ema(cl, 50), cl[-1]
    if last > e50 and e20 > e50: return 1
    if last < e50 and e20 < e50: return -1
    return 0

def detect(c, want=0):
    n = len(c)
    if n < 60:
        return None
    body = [abs(x["cl"] - x["o"]) for x in c]
    for i in range(n - 2, max(25, n - 70) - 1, -1):
        avg = sum(body[i - 20:i]) / 20
        if not avg or body[i] < 1.5 * avg:
            continue
        d = 1 if c[i]["cl"] > c[i]["o"] else -1
        if want and d != want:
            continue
        j = -1
        for k in range(i - 1, i - 6, -1):
            if (1 if c[k]["cl"] > c[k]["o"] else -1) != d:
                j = k; break
        if j < 0:
            continue
        ob_lo, ob_hi = c[j]["l"], c[j]["h"]
        end = max(x["h"] for x in c[i:]) if d == 1 else min(x["l"] for x in c[i:])
        start = ob_lo if d == 1 else ob_hi
        rng = abs(end - start)
        if rng <= 0:
            continue
        f = (lambda r: end - r * rng) if d == 1 else (lambda r: end + r * rng)
        a, b = f(0.618), f(0.786)
        zlo, zhi = max(ob_lo, min(a, b)), min(ob_hi, max(a, b))
        if zlo >= zhi:
            continue
        fvg = False
        for k in range(j + 1, min(i + 1, n - 2) + 1):
            if d == 1 and c[k - 1]["h"] < c[k + 1]["l"]: fvg = True
            if d == -1 and c[k - 1]["l"] > c[k + 1]["h"]: fvg = True
        if not fvg:
            continue
        dead = used = False
        for k in range(i + 1, n):
            if (c[k]["cl"] < ob_lo) if d == 1 else (c[k]["cl"] > ob_hi): dead = True
            if k < n - 1 and c[k]["l"] <= zhi and c[k]["h"] >= zlo: used = True
        if dead:
            continue
        last = c[-1]
        in_zone = last["l"] <= zhi and last["h"] >= zlo
        return dict(dir=d, lo=zlo, hi=zhi, in_zone=in_zone, used=used, price=last["cl"], age=n - 1 - i)
    return None

def fmt(p):
    return f"{p:.5f}" if p < 10 else f"{p:.3f}" if p < 500 else f"{p:.2f}"

def send(text):
    print(text)
    if not (TG_TOKEN and TG_CHAT):
        print("(Telegram not set up, message not sent)"); return
    data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": text}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data, timeout=30)

def main():
    if not KEY:
        sys.exit("TWELVE_KEY is missing")
    try:
        seen = json.load(open(STATE_FILE))
    except Exception:
        seen = {}
    now, errors, msgs = {}, 0, []
    for sym in PAIRS:
        for tf in TFS:
            try:
                want, tl = 0, ""
                if USE_TREND:
                    tr = trend(candles(sym, HTF[tf]))
                    tl = f"{LBL[HTF[tf]]} trend {'up' if tr == 1 else 'down' if tr == -1 else 'flat'}"
                    if not tr:
                        continue
                    want = tr
                h = detect(candles(sym, tf), want)
                if not h:
                    continue
                sid = f"{sym}|{tf}|{h['dir']}|{round(h['lo'], 4)}"
                stage = 1 if h["in_zone"] else 0
                now[sid] = stage
                if sid not in seen or stage > seen[sid]:
                    status = "IN ZONE" if h["in_zone"] else "Tapped, price outside" if h["used"] else "Waiting for price"
                    msgs.append(f"{'BUY' if h['dir'] == 1 else 'SELL'} {sym} {LBL[tf]}\n"
                                f"Zone {fmt(h['lo'])} to {fmt(h['hi'])}\nPrice {fmt(h['price'])}\n"
                                f"{status}\n{tl}")
            except Exception as e:
                errors += 1
                print(f"{sym} {LBL.get(tf, tf)}: {e}")
    for m in msgs:
        send(m)
    if not msgs:
        print("No new setups.")
    json.dump(now, open(STATE_FILE, "w"))
    if errors:
        sys.exit(1)

if __name__ == "__main__":
    main()
