"""Independent, bounded extended-hours scanner. No order execution."""
import asyncio
import math
import os
import re
import time
from statistics import median
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import httpx
import storage
import json
from rebound_performance import Ledger

NY = ZoneInfo("America/New_York")
SNAPSHOT = {"status": "starting", "rows": [], "coverage": "waiting"}
CACHE = {}
QUEUE = {}
PERFORMANCE = Ledger()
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
    return sorted({b["t"]: b for b in rows}.values(), key=lambda b: b["t"])


def aggregate(bars, minutes, now):
    """Aggregate observed 5m OHLC, aligned to exchange-local session clocks.
    No overnight joins, forward fills or unfinished candles."""
    groups = {}
    for b in bars:
        t = b["t"]
        start = t.replace(minute=t.minute // minutes * minutes, second=0, microsecond=0)
        groups.setdefault(start, []).append(b)
    result = []
    for t, rows in sorted(groups.items()):
        if t + timedelta(minutes=minutes) > now:
            continue
        rows.sort(key=lambda b:b["t"])
        low_bar = min(rows,key=lambda b:b["l"])
        result.append({"t":t,"o":rows[0]["o"],"h":max(b["h"] for b in rows),
                       "l":low_bar["l"],"c":rows[-1]["c"],"low_at":low_bar["t"],
                       "high_at":max(rows,key=lambda b:b["h"])["t"],
                       "coverage":len(rows)/(minutes//5)})
    return result


def support_zones(after, launch, peak, now):
    """Find confirmed lower-wick rejections, then merge bounded price zones.
    Multiple timeframes of the same underlying low count as one observation."""
    frames = {5:aggregate(after,5,now),15:aggregate(after,15,now),60:aggregate(after,60,now)}
    launch_bar = after[launch]
    candidates = [{"price":launch_bar["l"],"tf":5,"at":launch_bar["t"],
                   "launch":True,"wick":False}]
    for tf, seq in frames.items():
        for i in range(1,len(seq)-2):
            b = seq[i]
            if b["coverage"] < (1 if tf==5 else 2/3):
                continue
            before, after1, after2 = seq[i-1],seq[i+1],seq[i+2]
            if any((y["t"]-x["t"]).total_seconds()!=tf*60
                   for x,y in ((before,b),(b,after1),(after1,after2))):
                continue
            span = b["h"]-b["l"]
            if span<=0 or b["l"]>=peak:
                continue
            lower_wick = min(b["o"],b["c"])-b["l"]
            pivot = b["l"]<=min(before["l"],after1["l"],after2["l"])
            rejection = lower_wick/span>=.25 and (b["c"]-b["l"])/span>=.55
            bounce = max(after1["c"],after2["c"])>=b["l"]*1.02
            if pivot and rejection and bounce:
                candidates.append({"price":b["l"],"tf":tf,"at":b["low_at"],
                                   "launch":False,"wick":True})
    # Launch candle is a candidate, not a confirmed lower-wick rejection.
    # Higher-frame confluence for a launch requires observed underlying candles.
    for tf in (15,60):
        for b in frames[tf]:
            if (b["coverage"]>=2/3 and b["low_at"]==launch_bar["t"]
                    and b["l"]==launch_bar["l"] and b["c"]>=b["l"]*1.02
                    and b["h"]>b["l"] and (min(b["o"],b["c"])-b["l"])/(b["h"]-b["l"])>=.25):
                candidates.append({"price":b["l"],"tf":tf,"at":b["low_at"],"launch":True,"wick":True})
    ranges=[(b["h"]-b["l"])/b["c"] for b in after if b["c"]>0]
    tolerance=max(.01,min(.02,median(ranges)*.35 if ranges else .01))
    groups=[]
    for item in sorted(candidates,key=lambda x:x["price"]):
        if not 0<item["price"]<peak:
            continue
        if not groups or item["price"]>groups[-1][0]["price"]*(1+tolerance):
            groups.append([])
        groups[-1].append(item)
    zones=[]
    for group in groups:
        low=min(x["price"] for x in group)
        high=max(x["price"] for x in group)
        # One continuous cluster of lows is one test, even across timeframes.
        times=sorted(set(x["at"] for x in group if x["wick"]))
        touches=0
        last=None
        for t in times:
            if last is None or (t-last).total_seconds()>=900:
                touches+=1
            last=t
        frames_hit=sorted(set(x["tf"] for x in group))
        zones.append({"low":low,"high":high,"price":round(median(sorted(set(x["price"] for x in group))),8),
                      "frames":frames_hit,"touches":touches,"launch":any(x["launch"] for x in group),
                      "wick":any(x["wick"] for x in group),"formed_at":min(x["at"] for x in group).isoformat()})
    return sorted(zones,key=lambda z:z["high"],reverse=True)


def public_candles(after,pre,now):
    result={}
    for tf in (5,15,60):
        rows=aggregate(after,tf,now)+aggregate(pre,tf,now)
        result[str(tf)]=[{"t":b["t"].isoformat(),"o":b["o"],"h":b["h"],"l":b["l"],
                          "c":b["c"],"coverage":round(b["coverage"],2)} for b in rows][-120:]
    return result


def broken_zones(zones, after, pre, peak_at):
    """Two consecutive completed 5m closes below the lower wick zone.
    A wick alone never breaks a zone; missing intervals do not confirm a break.
    Do not apply earlier candles to a zone that has not formed yet."""
    for z in zones:
        formed = datetime.fromisoformat(z["formed_at"])
        threshold = z["low"]*.99
        z["broken"] = False
        z["broken_at"] = None
        for seq in (after, pre):
            for a,b in zip(seq,seq[1:]):
                if (a["t"]>=max(formed,peak_at) and a["c"]<threshold and b["c"]<threshold
                        and (b["t"]-a["t"]).total_seconds()==300):
                    z["broken"] = True
                    z["broken_at"] = b["t"].isoformat()
                    break
            if z["broken"]:
                break
    return zones


def select_zone(zones):
    """Keep monitoring the highest remaining zone until an actual break."""
    return next((z for z in zones if not z["broken"]), None)


ALERT_LABELS={"approaching":"اقترب من الدعم","testing":"يلامس الدعم",
              "rebound":"بداية ارتداد","ready":"دخل الأجهز"}
STATE_ORDER={"ready":0,"rebound":1,"testing":2,"approaching":3,
             "pullback":4,"detected":5,"moved":6,"stale":7}


def pre_stage(pre,zone):
    """Early stages from completed candles, not live ticks.
    A 5% approach is a watch signal, not confirmation of a bounce."""
    if not pre or not zone:
        return "detected"
    low,high=zone["low"],zone["high"]
    last=pre[-1]
    price=last["c"]
    # Exact contact band with 1% tolerance for market microstructure.
    touches=lambda b:b["l"]<=high*1.01 and b["h"]>=low*.99
    if price>high*1.05:
        return "moved" if any(touches(b) for b in pre) else "pullback"
    if price<low*.99:
        return "testing" # pending confirmation of a breach
    pair=pre[-2:]
    if (len(pair)==2 and (pair[1]["t"]-pair[0]["t"]).total_seconds()==300
            and any(touches(b) for b in pair)
            and all(b["l"]>=low*.99 and high<=b["c"]<=high*1.05 for b in pair)):
        return "ready"
    span=last["h"]-last["l"]
    wick=min(last["o"],last["c"])-last["l"]
    if touches(last) and price>=high and span>0 and wick/span>=.25 and (price-last["l"])/span>=.55:
        return "rebound"
    if touches(last):
        return "testing"
    if high<=price<=high*1.05:
        return "approaching"
    return "testing"


def daily_bars(chart, now):
    """Prior completed regular-session candles, after the latest observed split."""
    if not chart:
        return []
    try:
        q=chart["indicators"]["quote"][0]
        split_days=[datetime.fromtimestamp(int(e.get("date",k)),NY).date()
                    for k,e in (chart.get("events",{}).get("splits") or {}).items()]
        cutoff=max(split_days,default=None)
        rows=[]
        for i,ts in enumerate(chart.get("timestamp",[])):
            t=datetime.fromtimestamp(ts,NY)
            if t.date()>=now.date() or (cutoff and t.date()<=cutoff):
                continue
            try:
                o,h,l,c=[number(q[k][i]) for k in ("open","high","low","close")]
            except (KeyError,IndexError,TypeError):
                continue
            if None in (o,h,l,c) or h<max(o,c) or l>min(o,c):
                continue
            rows.append({"t":t,"o":o,"h":h,"l":l,"c":c,"coverage":1,"high_at":t})
        return sorted({b["t"].date():b for b in rows}.values(),key=lambda b:b["t"])
    except (KeyError,IndexError,TypeError,ValueError,OverflowError,OSError):
        return []


def resistance_zones(after, pre, daily, price, now):
    """Observed swing highs and upper-wick rejections, never invented prices.
    Group nearby levels; one underlying high is one rejection across frames.
    Use only completed candles and require a subsequent decline."""
    candidates=[]
    for seq,tf in [(aggregate(s,f,now),f) for s in (after,pre) for f in (5,15,60)]+[(daily,1440)]:
        for i,b in enumerate(seq[:-1]):
            nxt=seq[i+1]
            prev=seq[i-1] if i else None
            if b["coverage"]<2/3 or nxt["coverage"]<2/3:
                continue
            if tf!=1440:
                if (nxt["t"]-b["t"]).total_seconds()!=tf*60:
                    continue
                if prev and (b["t"]-prev["t"]).total_seconds()!=tf*60:
                    continue
            elif (nxt["t"].date()-b["t"].date()).days>5:
                continue
            span=b["h"]-b["l"]
            if span<=0:
                continue
            high=b["h"]
            top=max(b["o"],b["c"])
            upper_wick=(high-top)/span>=.25
            pivot=(prev is None or high>=prev["h"]) and high>=nxt["h"]
            rejected=nxt["c"]<=high*.98 and nxt["h"]<=high
            if pivot and rejected:
                at=b["high_at"]
                candidates.append({"price":high,"tf":tf,"at":at,"kind":"wick" if upper_wick else "peak"})
                # A body-top is a separate level only when repeated independently.
                if high>top*1.01 and nxt["c"]<=top*.98:
                    candidates.append({"price":top,"tf":tf,"at":at,"kind":"body"})
    # The closing after-hours candle can itself be the session high.
    # Require observed rejection in the next pre-market, not an assumed open.
    if after and pre:
        peak_bar=max(after,key=lambda b:b["h"])
        peak=peak_bar["h"]
        if peak_bar is after[-1] and pre[0]["h"]<=peak and pre[0]["c"]<=peak*.98:
            span=peak_bar["h"]-peak_bar["l"]
            wick=span>0 and (peak-max(peak_bar["o"],peak_bar["c"]))/span>=.25
            candidates.append({"price":peak,"tf":5,"at":peak_bar["t"],"kind":"wick" if wick else "peak"})
    groups=[]
    for c in sorted(candidates,key=lambda c:c["price"]):
        if not groups or c["price"]>groups[-1][0]["price"]*1.015:
            groups.append([])
        groups[-1].append(c)
    zones=[]
    for group in groups:
        times=sorted(set(c["at"] for c in group))
        distinct=[]
        for t in times:
            if not distinct or (t-distinct[-1]).total_seconds()>=900:
                distinct.append(t)
        actual=[c for c in group if c["kind"]!="body"]
        if not actual and len(distinct)<2:
            continue
        low=min(c["price"] for c in group)
        high=max(c["price"] for c in group)
        latest=max(times)
        # An earlier broken zone cannot remain a resistance merely because
        # its original high is still present in the historical data.
        def confirmed_break(seq, daily_frame=False):
            for a,b in zip(seq,seq[1:]):
                contiguous=((b["t"]-a["t"]).total_seconds()==300 if not daily_frame
                            else 0<(b["t"].date()-a["t"].date()).days<=5)
                if contiguous and a["t"]>latest and a["c"]>high and b["c"]>high:
                    return True
            return False
        if high<=price or any(confirmed_break(s) for s in (after,pre)) or confirmed_break(daily,True):
            continue
        frames=sorted(set(c["tf"] for c in group))
        touches=len(distinct)
        zones.append({"low":low,"high":high,"price":round(median([c["price"] for c in group]),8),
                      "frames":frames,"touches":touches,"kinds":sorted(set(c["kind"] for c in group)),
                      "strength":"strong" if touches>=3 or (touches>=2 and len(frames)>=2) else
                                 "medium" if touches>=2 or len(frames)>=2 else "single",
                      "last_rejection":latest.isoformat()})
    return sorted(zones,key=lambda z:(z["low"],z["high"]))


def resistance_targets(zones, price):
    """At most three actual overhead zones, 0.5% before their lower boundary."""
    result=[]
    for z in zones:
        target=round(z["low"]*.995,8)
        if target<=price:
            continue
        result.append({"price":target,"pct":pct(target,price),"resistance":z})
        if len(result)>=3:
            break
    return result


def analyze(symbol, chart, now=None, daily_chart=None):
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
    if (now.date() - day).days > 4 or (minute(now)>=960 and day!=now.date()):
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
    if peak < close["c"]*1.50:
        return None
    # Launch: first completed candle with a >=10% body or a close >=10% above
    # regular close. Local pullback lows before the peak supply support levels.
    run = after[:peak_i+1]
    detected_launch = next((i for i,b in enumerate(run)
                   if b["c"] >= close["c"]*1.10 or b["c"] >= b["o"]*1.10), None)
    launch = detected_launch if detected_launch is not None else 0
    launch_bar=run[launch]
    launch_candle={"at":launch_bar["t"].isoformat(),
                   "open":launch_bar["o"],"high":launch_bar["h"],"low":launch_bar["l"],
                   "close":launch_bar["c"],"midpoint":round((launch_bar["h"]+launch_bar["l"])/2,8),
                   "body_pct":pct(launch_bar["c"],launch_bar["o"]),
                   "from_regular_close_pct":pct(launch_bar["c"],close["c"]),
                   "confirmed_rule":detected_launch is not None,"timeframe":5}
    zones = support_zones(after,launch,peak,now)
    # A pre-market on the next observed exchange date; no mixing sessions.
    later = [b for b in bars if b["t"].date() > day and 240 <= minute(b["t"]) < 570]
    pre = [b for b in later if b["t"].date() == later[0]["t"].date()] if later else []
    # No previous pre-market can be recycled into today's opportunity.
    if pre and pre[0]["t"].date()!=now.date():
        return None
    price = (pre or after)[-1]["c"]
    last = (pre or after)[-1]
    state = "detected"
    broken_zones(zones,after,pre,after[peak_i]["t"])
    zone = select_zone(zones)
    support = zone["price"] if zone else None
    distance = pct(price, support) if support else None
    active_pre = bool(pre and pre[-1]["t"].date() == now.date() and 240 <= minute(now) < 570)
    recent = (now - last["t"]).total_seconds() <= 1200
    if not zone:
        state = "failed" if zones else "detected"
    if pre and zone:
        state=pre_stage(pre,zone)
        if not active_pre or not recent:
            state="stale"
    daily=daily_bars(daily_chart,now)
    resistances=resistance_zones(after,pre,daily,price,now)
    targets=resistance_targets(resistances,price)
    # If the price is already inside the nearest resistance, do not skip it
    # and falsely present a distant target as unobstructed upside.
    nearest_clear=bool(resistances and resistances[0]["low"]*.995>price)
    target=targets[0]["price"] if targets and nearest_clear else None
    stop=zone["low"]*.99 if zone else None
    if state=="ready" and (not nearest_clear or not target or pct(target,price)<20
                            or not stop or target-price<2*(price-stop)):
        state="testing"
    # Stage age refers to completed data, not worker wall-clock time.
    stage_at=(last["t"]+timedelta(minutes=5)).isoformat()
    return {"symbol": symbol, "session": day.isoformat(), "after_gain": gain,
            "after_peak": peak, "regular_close": close["c"], "price": price,
            "pre_change": pct(price, peak) if pre else None, "support": support,
            "distance": distance, "stop": stop, "target": target,
            "target_pct": pct(target, price) if target else None, "state": state,
            "launch_at": run[launch]["t"].isoformat(), "launch_candle":launch_candle,
            "launch_low_distance_pct":pct(price,launch_candle["low"]),
            "launch_midpoint_distance_pct":pct(price,launch_candle["midpoint"]),
            "last_bar": last["t"].isoformat(),
            "recent": recent, "path": [b["c"] for b in (after+pre)][-120:],
            "zones":zones,"active_zone":zone,"candles":public_candles(after,pre,now),
            "pre_session":pre[0]["t"].date().isoformat() if pre else None,
            "stage_at":stage_at,"support_version":3,
            "resistances":resistances,"targets":targets,"daily_resistance_status":"available" if len(daily)>=2 else "unavailable",
            "pre_open_reference":pre[0]["o"] if pre else None,"resistance_version":1}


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
        if row.get("state")=="failed" or row.get("support_version")!=3:
            continue
        try:
            age = (now-datetime.fromisoformat(row["last_bar"])).total_seconds()
        except (ValueError, KeyError, TypeError):
            age = 999999
        row["recent"] = 0<=age<=1200 and 0<=snapshot_age<=120
        if row["state"] in ALERT_LABELS and (not row["recent"] or local.weekday()>=5
                or row.get("pre_session")!=local.date().isoformat()
                or not 240<=minute(local)<570 or out.get("status")!="ok"):
            row["state"]="stale"
        rows.append(row)
    rows.sort(key=lambda r:(STATE_ORDER.get(r["state"],9),abs(r["distance"]) if r.get("distance") is not None else 9999,-r["after_gain"]))
    out["rows"] = rows
    out["alerts"] = current_alerts(rows,now)
    out["performance"] = PERFORMANCE.public(now)
    return out


def current_alerts(rows, now):
    """One current alert per symbol; never re-emit old or invalid states."""
    local=now.astimezone(NY)
    if local.weekday()>=5 or not 240<=minute(local)<570:
        return []
    alerts=[]
    for r in rows:
        state=r.get("state")
        if state not in ALERT_LABELS or not r.get("recent") or r.get("pre_session")!=local.date().isoformat():
            continue
        stamp=r.get("stage_at")
        try:
            age=(now-datetime.fromisoformat(stamp)).total_seconds()
        except (TypeError,ValueError):
            continue
        if not 0<=age<=1200:
            continue
        label=ALERT_LABELS[state]
        alerts.append({"id":r["symbol"]+":"+state+":"+stamp,"symbol":r["symbol"],
                       "kind":"rebound_alert","state":state,"section":"rebound",
                       "at":stamp,"text":r["symbol"]+" · Rebound Hunt · "+label,
                       "data":{"label":label,"support":r.get("support"),"distance":r.get("distance")}})
    return alerts[:12]


def alerts():
    return view()["alerts"]


def observed_time(value, divisor):
    try:
        return datetime.fromtimestamp(float(value)/divisor,NY)
    except (TypeError,ValueError,OverflowError,OSError):
        return None


def snapshot_candidates(payload, now=None):
    """One market-wide snapshot is a prefilter, never a verified signal.
    Compare timestamped AFTER prints with the regular-session close (day.c).
    Never use day.h, previous close, regular or pre-market moves for discovery.
    Retain a 35% prefilter to allow for feed differences; Yahoo verifies 50%."""
    now=(now or datetime.now(timezone.utc)).astimezone(NY)
    found={}
    for item in payload.get("tickers") or []:
        symbol=str(item.get("ticker") or "")
        if not SYMBOL.fullmatch(symbol):
            continue
        close=number((item.get("day") or {}).get("c"))
        if close is None:
            continue
        m=item.get("min") or {}
        trade=item.get("lastTrade") or {}
        values=[]
        for value,stamp,divisor in ((m.get("h"),m.get("t"),1000),(trade.get("p"),trade.get("t"),1_000_000_000)):
            t=observed_time(stamp,divisor)
            v=number(value)
            if t and v and t.date()==now.date() and 960<=minute(t)<1200 and t<=now:
                values.append(pct(v,close))
        if values and max(values)>=35:
            found[symbol]=max(values)
    return found


def retain_candidate(queue,symbol,session,gain):
    old=queue.get(symbol)
    if not old or old.get("session")!=session or gain>old.get("gain",0):
        queue[symbol]={"session":session,"gain":gain}


def merge_result(old,row,session):
    # Once all supports have broken in pre-market, never re-enter that session,
    # even if a later response revises the candle history.
    if old and old.get("state")=="failed" and old.get("pre_session") and old.get("session")==session:
        return old
    if (old and old.get("session")==session and old.get("state")==row.get("state")
            and old.get("active_zone")==row.get("active_zone") and old.get("stage_at")):
        row["stage_at"]=old["stage_at"]
    return row


def session_current(session, local):
    try:
        day=datetime.fromisoformat(session).date()
    except (ValueError,TypeError):
        return False
    if minute(local)>=960 and local.weekday()<5:
        return day==local.date()
    # No holiday-calendar dependency: retain only the preceding weekday.
    # This is deliberately conservative on exchange holidays.
    previous=local.date()-timedelta(days=1)
    while previous.weekday()>=5:
        previous-=timedelta(days=1)
    return day==previous


async def worker(get_tracked, massive_get):
    global SNAPSHOT
    try:
        saved=await asyncio.to_thread(storage.load,("rebound_hunt_v1","rebound_performance_v1"))
        PERFORMANCE.records=saved.get("rebound_performance_v1") or {}
        PERFORMANCE.prune(datetime.now(timezone.utc))
        obj=saved.get("rebound_hunt_v1") or {}
        CACHE.update(obj.get("rows") or {})
        QUEUE.update(obj.get("candidates") or {})
    except Exception:
        pass
    await asyncio.sleep(20)
    attempts={}
    daily_cache={}
    last_discovery=0
    last_saved=None
    last_performance=None
    coverage="tracked"
    discovery_error=None
    key=os.environ.get("MASSIVE_API_KEY","").strip()
    async with httpx.AsyncClient(timeout=10,follow_redirects=True,
                                 headers={"User-Agent":"Mozilla/5.0 SnipeLab"}) as client:
        while True:
            try:
                now=datetime.now(timezone.utc)
                local=now.astimezone(NY)
                tracked=get_tracked()
                # Grace period allows delayed snapshots to deliver late after-hours bars.
                after_window=local.weekday()<5 and 960<=minute(local)<1230
                pre_window=local.weekday()<5 and 240<=minute(local)<570
                active=after_window or pre_window
                for sym,item in list(QUEUE.items()):
                    if not session_current(item.get("session"),local):
                        QUEUE.pop(sym,None)
                for sym in list(daily_cache):
                    if not session_current(daily_cache[sym][0],local):
                        daily_cache.pop(sym,None)
                for sym,row in list(CACHE.items()):
                    if row.get("support_version")!=3 or not session_current(row.get("session"),local):
                        CACHE.pop(sym,None)
                if after_window and key and time.time()-last_discovery>90:
                    last_discovery=time.time()
                    try:
                        r=await massive_get(client,"https://api.massive.com/v2/snapshot/locale/us/markets/stocks/tickers",key)
                        r.raise_for_status()
                        payload=r.json()
                        if not payload.get("tickers"):
                            raise ValueError("Empty snapshot")
                        for sym,gain in snapshot_candidates(payload,now).items():
                            retain_candidate(QUEUE,sym,local.date().isoformat(),gain)
                        coverage="snapshot_candidates"
                        discovery_error=None
                    except Exception as exc:
                        coverage="tracked"
                        discovery_error=type(exc).__name__
                if after_window:
                    # Fallback tracked names are only probes, not signals. Never
                    # admit them based on regular-session highs. Bounded rotation.
                    for sym in tracked:
                        if SYMBOL.fullmatch(sym):
                            retain_candidate(QUEUE,sym,local.date().isoformat(),0)
                for sym,row in CACHE.items():
                    retain_candidate(QUEUE,sym,row["session"],row["after_gain"])
                if active:
                    daily_budget=1
                    # Three serial probes/cycle. During pre-market, verified names
                    # first; no new pre-market movers enter the discovery queue.
                    due=[s for s in QUEUE if time.time()-attempts.get(s,0)>90
                         and not (CACHE.get(s,{}).get("state")=="failed" and CACHE.get(s,{}).get("pre_session"))]
                    due.sort(key=lambda s:(0 if pre_window and s in CACHE else 1 if QUEUE[s]["gain"]>=35 else 2,
                                           attempts.get(s,0),-QUEUE[s]["gain"]))
                    for sym in due[:3]:
                        attempts[sym]=time.time()
                        session=QUEUE[sym]["session"]
                        try:
                            r=await client.get("https://query1.finance.yahoo.com/v8/finance/chart/"+sym,
                                params={"range":"5d","interval":"5m","includePrePost":"true","events":"splits"})
                            r.raise_for_status()
                            result=(r.json().get("chart",{}).get("result") or [None])[0]
                            if result is None:
                                continue
                            observed=datetime.now(timezone.utc)
                            row=analyze(sym,result,observed)
                            PERFORMANCE.ingest(sym,bars_from_chart(result,observed),observed,row)
                            if row and row["session"]==session and row["price"]<10:
                                # One additional daily request per cycle, only for
                                # verified after-hours candidates, cached by session.
                                saved_daily=daily_cache.get(sym)
                                if saved_daily and saved_daily[0]!=session:
                                    saved_daily=None
                                if daily_budget and (not saved_daily or
                                        (not saved_daily[2] and time.time()-saved_daily[1]>900)):
                                    daily_budget-=1
                                    dchart=None
                                    try:
                                        dr=await client.get("https://query1.finance.yahoo.com/v8/finance/chart/"+sym,
                                            params={"range":"3mo","interval":"1d","includePrePost":"false","events":"splits"})
                                        dr.raise_for_status()
                                        dchart=(dr.json().get("chart",{}).get("result") or [None])[0]
                                        if not daily_bars(dchart,datetime.now(timezone.utc)):
                                            dchart=None
                                    except Exception:
                                        pass
                                    saved_daily=(session,time.time(),dchart)
                                    daily_cache[sym]=saved_daily
                                if saved_daily and saved_daily[2]:
                                    row=analyze(sym,result,datetime.now(timezone.utc),saved_daily[2]) or row
                                CACHE[sym]=merge_result(CACHE.get(sym),row,session)
                            elif not (CACHE.get(sym,{}).get("state")=="failed" and CACHE.get(sym,{}).get("pre_session")):
                                CACHE.pop(sym,None)
                        except Exception:
                            pass
                        finally:
                            await asyncio.sleep(1)
                observed=datetime.now(timezone.utc)
                extra=PERFORMANCE.due(observed,attempts)
                if extra:
                    attempts[extra]=observed.timestamp()
                    try:
                        rr=await client.get('https://query1.finance.yahoo.com/v8/finance/chart/'+extra,params={'range':'5d','interval':'5m','includePrePost':'true','events':'splits'})
                        rr.raise_for_status()
                        result=(rr.json().get('chart',{}).get('result') or [None])[0]
                        if result:
                            observed=datetime.now(timezone.utc)
                            PERFORMANCE.ingest(extra,bars_from_chart(result,observed),observed)
                    except Exception:
                        pass
                rows=[]
                excluded=0
                for sym,row in CACHE.items():
                    if row.get("state")=="failed":
                        excluded+=1
                        continue
                    info=tracked.get(sym,{})
                    rows.append({**row,"available":info.get("available"),"free_float":info.get("free_float")})
                rows.sort(key=lambda r:(STATE_ORDER.get(r["state"],9),abs(r["distance"]) if r.get("distance") is not None else 9999,-r["after_gain"]))
                SNAPSHOT={"status":"ok" if active else "closed","rows":rows,
                          "coverage":coverage,"discovery_error":discovery_error,
                          "candidate_count":len(QUEUE),"excluded_count":excluded,
                          "generated_at":now.isoformat()}
                observed=datetime.now(timezone.utc)
                if active:
                    for row in rows:
                        PERFORMANCE.enroll(row,observed)
                PERFORMANCE.prune(observed)
                perf=json.dumps(PERFORMANCE.records,sort_keys=True,separators=(",",":"))
                if perf!=last_performance:
                    await asyncio.to_thread(storage.save,{"rebound_performance_v1":json.loads(perf)})
                    last_performance=perf
                current={"rows":dict(CACHE),"candidates":dict(QUEUE)}
                if current!=last_saved:
                    await asyncio.to_thread(storage.save,{"rebound_hunt_v1":current})
                    last_saved=current
            except Exception:
                SNAPSHOT={**SNAPSHOT,"status":"error"}
            await asyncio.sleep(30)
