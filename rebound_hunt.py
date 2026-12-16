"""Independent, bounded extended-hours scanner. No order execution."""
import asyncio
import math
import os
import re
import time
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import httpx
import storage

NY = ZoneInfo("America/New_York")
SNAPSHOT = {"status": "starting", "rows": [], "coverage": "waiting"}
CACHE = {}
QUEUE = {}
SYMBOL = re.compile(r"^[A-Z][A-Z0-9.-]{0,11}$")


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) and n > 0 else None
    except (ValueError, TypeError):
        return None


def pct(value, base):
    return round((value / base - 1) * 100, 2)


def minute(dt):
    return dt.hour * 60 + dt.minute


def bars_from_chart(chart, now):
    q = chart["indicators"]["quote"][0]
    rows = []
    for i, ts in enumerate(chart.get("timestamp", [])):
        try:
            dt = datetime.fromtimestamp(ts, NY)
            if dt + timedelta(minutes=5) > now:
                continue
            o, h, l, c = [number(q[k][i]) for k in ("open", "high", "low", "close")]
            if None in (o, h, l, c) or h < max(o, c) or l > min(o, c):
                continue
            rows.append({"t": dt, "o": o, "h": h, "l": l, "c": c})
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return sorted(rows, key=lambda b: b["t"])


def analyze(symbol, chart, now=None):
    now = (now or datetime.now(timezone.utc)).astimezone(NY)
    bars = bars_from_chart(chart, now)
    # Standard full-day close must be an observed completed 15:55 bar.
    # Short sessions or absent close data are not guessed.
    closes = [b for b in bars if minute(b["t"]) == 955
              and (b["t"].date() < now.date() or minute(now) >= 960)]
    if not closes:
        return None
    close = closes[-1]
    day = close["t"].date()
    if (now.date() - day).days > 4:
        return None
    # Reject split events at either end of the comparison (or in between).
    for key, event in (chart.get("events", {}).get("splits") or {}).items():
        try:
            split_day = datetime.fromtimestamp(int(event.get("date", key)), NY).date()
        except (ValueError, TypeError):
            return None
        if day <= split_day <= now.date():
            return None
    after = [b for b in bars if b["t"].date() == day and 960 <= minute(b["t"]) < 1200]
    if not after:
        return None
    peak_i = max(range(len(after)), key=lambda i: after[i]["h"])
    peak = after[peak_i]["h"]
    gain = pct(peak, close["c"])
    if gain < 50:
        return None
    # Launch: first completed candle with a >=10% body or a close >=10% above
    # regular close. Local pullback lows before the peak supply support levels.
    run = after[:peak_i+1]
    launch = next((i for i,b in enumerate(run)
                   if b["c"] >= close["c"]*1.10 or b["c"] >= b["o"]*1.10), 0)
    supports = [run[launch]["l"]]
    supports += [run[i]["l"] for i in range(max(1,launch),len(run)-1)
                 if run[i]["l"] <= min(run[i-1]["l"],run[i+1]["l"])]
    supports = sorted(set(s for s in supports if s < peak), reverse=True)
    # A pre-market on the next observed exchange date; no mixing sessions.
    later = [b for b in bars if b["t"].date() > day and 240 <= minute(b["t"]) < 570]
    pre = [b for b in later if b["t"].date() == later[0]["t"].date()] if later else []
    price = (pre or after)[-1]["c"]
    last = (pre or after)[-1]
    state = "detected"
    support = next((s for s in supports if price >= s*0.99), supports[-1] if supports else None)
    distance = pct(price, support) if support else None
    active_pre = bool(pre and pre[-1]["t"].date() == now.date() and 240 <= minute(now) < 570)
    recent = (now - last["t"]).total_seconds() <= 1200
    if pre and support:
        state = "pullback"
        if price < support*.99:
            state = "failed"
        elif abs(distance) <= 5:
            state = "testing"
            pair = pre[-2:]
            if (active_pre and recent and len(pair)==2
                    and (pair[1]["t"]-pair[0]["t"]).total_seconds()==300
                    and all(support*.99 <= b["l"] <= support*1.05
                            and support <= b["c"] <= support*1.05 for b in pair)):
                state = "ready"
    target = min(peak, pre[0]["o"]) if pre else peak
    stop = support*.99 if support else None
    if target <= price:
        target = None
    if state == "ready" and (not target or pct(target, price) < 20 or not stop
                              or target-price < 2*(price-stop)):
        state = "testing"
    return {"symbol": symbol, "session": day.isoformat(), "after_gain": gain,
            "after_peak": peak, "regular_close": close["c"], "price": price,
            "pre_change": pct(price, peak) if pre else None, "support": support,
            "distance": distance, "stop": stop, "target": target,
            "target_pct": pct(target, price) if target else None, "state": state,
            "launch_at": run[launch]["t"].isoformat(), "last_bar": last["t"].isoformat(),
            "recent": recent, "path": [b["c"] for b in (after+pre)][-120:]}


def view():
    out = dict(SNAPSHOT)
    now = datetime.now(timezone.utc)
    local = now.astimezone(NY)
    rows = []
    try:
        snapshot_age = (now-datetime.fromisoformat(out["generated_at"])).total_seconds()
    except (ValueError, KeyError, TypeError):
        snapshot_age = 999999
    if snapshot_age > 120 and out.get("status") != "starting":
        out["status"] = "stale"
    for item in out.get("rows", []):
        row = dict(item)
        try:
            age = (now-datetime.fromisoformat(row["last_bar"])).total_seconds()
        except (ValueError, KeyError, TypeError):
            age = 999999
        if row["state"] == "ready" and (age > 1200 or not 240 <= minute(local) < 570
                                          or out.get("status") != "ok"):
            row["state"] = "testing"
        row["recent"] = age <= 1200 and snapshot_age <= 120
        rows.append(row)
    out["rows"] = rows
    return out


def snapshot_candidates(payload):
    found = {}
    for item in payload.get("tickers") or []:
        symbol = str(item.get("ticker") or "")
        if not SYMBOL.fullmatch(symbol):
            continue
        day = item.get("day") or {}
        prev = number((item.get("prevDay") or {}).get("c"))
        close = number(day.get("c"))
        high = number(day.get("h"))
        trade = number((item.get("lastTrade") or {}).get("p"))
        ratios = [pct(x, y) for x in (high, trade, close) for y in (prev, close)
                  if x is not None and y is not None]
        if ratios and max(ratios) >= 35:
            found[symbol] = max(ratios)
    return found


async def worker(get_tracked, massive_get):
    global SNAPSHOT
    try:
        saved = await asyncio.to_thread(storage.load, ("rebound_hunt_v1",))
        CACHE.update((saved.get("rebound_hunt_v1") or {}).get("rows") or {})
    except Exception:
        pass
    await asyncio.sleep(20)
    attempts = {}
    last_discovery = 0
    last_saved = None
    discovered = {}
    coverage = "tracked"
    discovery_error = None
    key = os.environ.get("MASSIVE_API_KEY", "").strip()
    async with httpx.AsyncClient(timeout=10, follow_redirects=True,
                                 headers={"User-Agent":"Mozilla/5.0 SnipeLab"}) as client:
        while True:
            try:
                now = datetime.now(timezone.utc)
                local = now.astimezone(NY)
                tracked = get_tracked()
                active = local.weekday() < 5 and (240 <= minute(local) < 570 or 960 <= minute(local) < 1200)
                if active and key and time.time()-last_discovery > 120:
                    last_discovery = time.time()
                    try:
                        r = await massive_get(client, "https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers", key)
                        r.raise_for_status()
                        payload = r.json()
                        if not payload.get("tickers"):
                            raise ValueError("Empty snapshot")
                        discovered = snapshot_candidates(payload)
                        coverage = "snapshot_candidates"
                        discovery_error = None
                    except Exception as exc:
                        coverage = "tracked"
                        discovery_error = type(exc).__name__
                # Snapshot is discovery only; a Yahoo 5m after-hours bar must verify +50%.
                candidates = dict(discovered)
                for sym,q in tracked.items():
                    ref = number(q.get("previous_close"))
                    high = number(q.get("day_high"))
                    if ref and high and pct(high,ref)>=35 and SYMBOL.fullmatch(sym):
                        candidates[sym]=max(candidates.get(sym,0),pct(high,ref))
                for sym in CACHE:
                    candidates.setdefault(sym, 50)
                if active:
                    # 3 symbols per cycle, serial with a pause, never a full-universe burst.
                    due = sorted(candidates, key=lambda s:(attempts.get(s,0),-candidates[s]))
                    due = [s for s in due if time.time()-attempts.get(s,0)>90][:3]
                    for sym in due:
                        attempts[sym]=time.time()
                        try:
                            r=await client.get("https://query1.finance.yahoo.com/v8/finance/chart/"+sym,
                                params={"range":"5d","interval":"5m","includePrePost":"true","events":"splits"})
                            r.raise_for_status()
                            result=(r.json().get("chart",{}).get("result") or [None])[0]
                            if result is None:
                                continue
                            row=analyze(sym,result,datetime.now(timezone.utc))
                            if row and row["price"]<10:
                                CACHE[sym]=row
                            else:
                                CACHE.pop(sym,None)
                        except Exception:
                            pass
                        finally:
                            await asyncio.sleep(1)
                for sym,row in list(CACHE.items()):
                    try:
                        if (local.date()-datetime.fromisoformat(row["session"]).date()).days>4:
                            CACHE.pop(sym,None)
                    except (KeyError,ValueError,TypeError):
                        CACHE.pop(sym,None)
                rows=[]
                for sym,row in CACHE.items():
                    info=tracked.get(sym,{})
                    rows.append({**row,"available":info.get("available"),"free_float":info.get("free_float")})
                rows.sort(key=lambda r:(r["state"]!="ready", -r["after_gain"]))
                SNAPSHOT={"status":"ok" if active else "closed", "rows":rows,
                          "coverage":coverage, "discovery_error":discovery_error,
                          "candidate_count":len(candidates), "generated_at":now.isoformat()}
                if CACHE != last_saved:
                    await asyncio.to_thread(storage.save, {"rebound_hunt_v1":{"rows":CACHE}})
                    last_saved = dict(CACHE)
            except Exception:
                SNAPSHOT={**SNAPSHOT,"status":"error"}
            await asyncio.sleep(30)
