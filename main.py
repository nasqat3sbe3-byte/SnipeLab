# Support Retest release: closed 4H five-percent confirmation with dated readiness.
# Snipe AI release: durable isolated screening v2.
import asyncio
import math
import ftplib
import io
import os
import re
import json
import sys
from pathlib import Path
import time
from datetime import datetime, timezone, date, timedelta
from zoneinfo import ZoneInfo

import httpx
from risk_evidence import dated_risk_evidence
from rsi import normalized_closes, wilder_rsi
import websockets
from history import worker as historical_worker
import storage
import opportunities
import low_float
import focus
import hunt
import quiet_hunt
import market_pulse
import rebound_hunt
import economic_calendar
import watch_journal
from support_chart import worker as support_chart_worker, get as support_chart_get, retest_signal as support_retest_signal
from support_chart import CACHE as SUPPORT_PATTERN_CACHE, META as SUPPORT_CHART_META, load_cached as load_cached_chart, MAX_CACHED_CHARTS, WORKER_STATE as CHART_WORKER_STATE
from corporate_actions import worker as corporate_actions_worker, upcoming as upcoming_actions
from event_rules import borrow_events, ready_event, worker_health, strip_items
from bs4 import BeautifulSoup
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, Response

app = FastAPI(title="SnipeLab Engine", version="0.6.0")
BOOTED_AT = datetime.now(timezone.utc)

UNIVERSE_SEED = ["MSGY","WCT","NCT","EPOW","CPOP","LGCL","NRSN","HUBC","MGN","FGL","OMH","AIXI","SFWL","TNMG","LRHC","RCON","CXAI","YYAI","YXT","RBNE","CISS","IZM","GAUZ","LGHL","UCAR","HLSQ","ALP","GTBP","GOSS","JAGX","NFE","IPDN","NXXT","ENLV","STKH","TRIB","FFAI"]
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
FTP_HOST, FTP_USER, FTP_PASSWORD, FTP_FILE = "ftp2.interactivebrokers.com", "shortstock", "", "usa.txt"
SPLITS_URLS = ("https://stockanalysis.com/actions/splits/2026/", "https://stockanalysis.com/actions/splits/")
# Exchange-confirmed corporate actions supplement the lagging public calendar.
# Dates below are first split-adjusted TRADING dates, not legal effective times.
CONFIRMED_SPLITS = {
    "CHOW": {"symbol":"CHOW","company":"ChowChow Cloud International Holdings Limited",
             "effective_date":"2026-10-26","ratio":"1 for 10",
             "source":"Company SEC 6-K; first post-split trading session",
             "source_url":"https://www.sec.gov/Archives/edgar/data/2041829/000149315226046859/form6-k.htm"},
    "WHLR": {"symbol":"WHLR","company":"Wheeler Real Estate Investment Trust, Inc.",
             "effective_date":"2026-09-22","ratio":"1 for 9",
             "source":"Nasdaq Equity Corporate Actions ECA2026-666",
             "source_url":"https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-666"}
}


STATE = {
    "status":"starting","heartbeat":None,"heartbeat_count":0,"booted_at":BOOTED_AT.isoformat(),
    "universe_count":len(UNIVERSE_SEED),"last_universe_sync":None,"universe_error":None,"universe_attempts":0,"universe_source":"seed",
    "market_scan_count":0,"last_market_scan":None,"market_ok":0,"market_failed":0,"market_total_cached":0,"last_market_error":None,"market_cursor":0,"market_cycle":0,
    "borrow_scan_count":0,"last_borrow_scan":None,"borrow_ok":0,"borrow_missing":0,"last_borrow_error":None,
    "analytics_count":0,"last_analytics":None,"last_halt_scan":None,"halt_error":None,"last_news_scan":None,"news_error":None,"last_state_save":None,"persistence_error":None,"last_rsi_scan":None,"rsi_ok":0,"rsi_failed":0,"last_rsi_error":None,"pid":os.getpid(),
}
UNIVERSE = {s:{"symbol":s,"effective_date":None,"source":"seed"} for s in UNIVERSE_SEED}
QUOTES = {}
BORROW = {}
EVENTS = []
ANALYTICS = {}
TRAIL = {}
HALTS = {}
NEWS = {}
HISTORY = {}
LIVE_RSI = {}
BORROW_HISTORY = {}
RADAR_MEMORY = {}
FINNHUB_COUNTRIES = {}
FUNDAMENTALS = {}
CORPORATE_ACTIONS = {}
FUNDAMENTALS_STATUS = {"fmp":"idle","fmp_last_error":None,"fmp_last_scan":None,"finnhub":"idle","finnhub_last_error":None,"finnhub_last_scan":None}
STATE_FILE = Path(os.environ.get("SNIPELAB_STATE_FILE","/tmp/snipelab_state.json"))
_LAST_SAVE = 0.0

def load_persistent_state():
    try:
        d=storage.load(("universe","quotes","analytics","borrow","history","events","halts","borrow_history","radar_memory","finnhub_countries","fundamentals","corporate_actions"))
        STATE["restored_from_sqlite"]=bool(d)
        STATE["restored_at"]=utcnow().isoformat() if d else None
        if not d and STATE_FILE.exists():d=json.loads(STATE_FILE.read_text("utf-8"))
        UNIVERSE.update(d.get("universe") or {})
        QUOTES.update(d.get("quotes") or {})
        HALTS.update(d.get("halts") or {})
        ANALYTICS.update(d.get("analytics") or {})
        BORROW.update(d.get("borrow") or {})
        HISTORY.update(d.get("history") or {})
        EVENTS.extend((d.get("events") or [])[:100])
        BORROW_HISTORY.update(d.get("borrow_history") or {})
        RADAR_MEMORY.update(d.get("radar_memory") or {})
        FINNHUB_COUNTRIES.update(d.get("finnhub_countries") or {})
        FUNDAMENTALS.update(d.get("fundamentals") or {})
        CORPORATE_ACTIONS.update(d.get("corporate_actions") or {})
    except Exception as exc:
        STATE["persistence_error"]=f"load {type(exc).__name__}: {str(exc)[:100]}"

def save_persistent_state(force=False):
    global _LAST_SAVE
    now=time.time()
    if not force and now-_LAST_SAVE<60:return
    try:
        storage.save({"universe":UNIVERSE,"quotes":QUOTES,"analytics":ANALYTICS,"borrow":BORROW,"history":HISTORY,"events":EVENTS[:100],"halts":HALTS,"borrow_history":BORROW_HISTORY,"radar_memory":RADAR_MEMORY,"finnhub_countries":FINNHUB_COUNTRIES,"fundamentals":FUNDAMENTALS,"corporate_actions":CORPORATE_ACTIONS})
        _LAST_SAVE=now
        STATE["last_state_save"]=utcnow().isoformat(); STATE["persistence_error"]=None
    except Exception as exc:
        STATE["persistence_error"]=f"save {type(exc).__name__}: {str(exc)[:100]}"

def utcnow(): return datetime.now(timezone.utc)
def add_event(symbol, kind, text, data=None):
    data=data or {}
    # Event Center dedupe: one logical alert per symbol/event/session. Repeated
    # worker scans may update market data, but must not spam the same alert.
    session=str(data.get("market_day") or data.get("halt_date") or data.get("at") or utcnow().date().isoformat())[:10]
    if kind=="halt": dedupe=(symbol,kind,str(data.get("halt_date") or ""),str(data.get("halt_time") or ""),str(data.get("reason") or ""))
    elif kind in {"price_25","available_10k","available_zero","ready","launched","ignition"}: dedupe=(symbol,kind,session)
    else: dedupe=(symbol,kind,session,text)
    for e in EVENTS:
        if tuple(e.get("_dedupe") or ())==dedupe:return
        # Backward-compatible protection for restored events created before _dedupe existed.
        if e.get("symbol")==symbol and e.get("kind")==kind:
            ed=e.get("data") or {};es=str(ed.get("market_day") or ed.get("halt_date") or e.get("at") or "")[:10]
            if kind=="halt" and ed==data:return
            if kind in {"price_25","available_10k","available_zero","ready","launched","ignition"} and es==session:return
    EVENTS.insert(0,{"symbol":symbol,"kind":kind,"text":text,"at":utcnow().isoformat(),"data":data,"_dedupe":list(dedupe)})
    del EVENTS[100:]

async def heartbeat_loop():
    while True:
        STATE["status"]="running"; STATE["heartbeat"]=utcnow().isoformat(); STATE["heartbeat_count"]+=1
        await asyncio.sleep(10)

def apply_confirmed_splits():
    """Protect exchange-confirmed latest splits from stale calendar results."""
    changed=[]
    for sym,candidate in CONFIRMED_SPLITS.items():
        if candidate["effective_date"]>datetime.now(ZoneInfo("America/New_York")).date().isoformat():
            continue
        previous=UNIVERSE.get(sym) or {}
        old=previous.get("effective_date") or ""
        if old>candidate["effective_date"]:
            continue
        if old!=candidate["effective_date"]:
            HISTORY.pop(sym,None); ANALYTICS.pop(sym,None); TRAIL.pop(sym,None)
            changed.append(sym)
        if old!=candidate["effective_date"] or previous.get("source")!=candidate["source"]:
            UNIVERSE[sym]=dict(candidate)
    STATE["universe_count"]=len(UNIVERSE)
    return changed

async def fetch_direct_universe(client):
    await asyncio.sleep(0)
    merged={}
    errors=[]
    for url in SPLITS_URLS:
        try:
            r=await client.get(url,timeout=20); r.raise_for_status()
        except Exception as exc:
            errors.append(f"{url}: {type(exc).__name__}: {str(exc)[:80]}")
            continue
        soup=BeautifulSoup(r.text,"html.parser")
        for tr in soup.select("table tbody tr"):
            tds=[td.get_text(" ",strip=True) for td in tr.select("td")]
            if len(tds)<5 or tds[3].lower()!="reverse": continue
            try: eff=datetime.strptime(tds[0],"%b %d, %Y").date()
            except Exception: continue
            sym=tds[1].upper().strip()
            if sym and eff >= datetime.now(ZoneInfo("America/New_York")).date():
                CORPORATE_ACTIONS["calendar:"+sym] = {"symbol":sym,"kind":"reverse_split","label":"تقسيم مستقبلي","effective_date":eff.isoformat(),"source":"StockAnalysis","source_url":url,"ratio":tds[4]}
            if eff < date(2026,5,1) or eff > date(2026,12,30) or eff > utcnow().date(): continue
            if sym:
                candidate={"symbol":sym,"company":tds[2],"effective_date":eff.isoformat(),"ratio":tds[4],"source":"stockanalysis"}
                previous=merged.get(sym)
                if previous is None or candidate["effective_date"] > previous["effective_date"]:
                    merged[sym]=candidate
    if not merged: raise RuntimeError("empty direct split feed | "+" | ".join(errors))
    # Never replace a newer confirmed split with an older feed row.
    # When the latest split changes, invalidate calculations tied to the old date.
    for sym, candidate in merged.items():
        previous=UNIVERSE.get(sym) or {}
        old_date=previous.get("effective_date") or ""
        new_date=candidate["effective_date"]
        if old_date and old_date>new_date:
            continue
        if old_date!=new_date:
            HISTORY.pop(sym,None)
            ANALYTICS.pop(sym,None)
            TRAIL.pop(sym,None)
        UNIVERSE[sym]=candidate
    # Keep last known confirmed symbols when an upstream page is incomplete.
    apply_confirmed_splits()
    STATE["universe_count"]=len(UNIVERSE); STATE["last_universe_sync"]=utcnow().isoformat(); STATE["universe_error"]=None; STATE["universe_source"]="stockanalysis_plus_exchange_confirmed"
    return True

async def sync_universe(client):
    STATE["universe_attempts"]+=1
    apply_confirmed_splits()
    last_error=None
    try:
        if await fetch_direct_universe(client): return
    except Exception as exc:
        last_error=f"direct: {type(exc).__name__}"
    # Never fetch the legacy Qanas service: SnipeLab is fully independent.
    # Keep the last successfully synced universe when the public feed fails.
    # Render can be slow to wake up. Never leave the watcher empty while it retries.
    if not UNIVERSE:
        UNIVERSE.update({s:{"symbol":s,"effective_date":None,"source":"seed"} for s in UNIVERSE_SEED})
        STATE["universe_count"]=len(UNIVERSE)
    apply_confirmed_splits()
    STATE["universe_error"]=last_error or "StockAnalysis feed unavailable"; STATE["universe_source"]="exchange_confirmed_fallback" if STATE["last_universe_sync"] is None else STATE["universe_source"]

async def universe_loop():
    # Keep Northflank ingress healthy before any external scraping starts.
    await asyncio.sleep(3)
    headers={"User-Agent":"Mozilla/5.0 SnipeLab/2.0"}
    async with httpx.AsyncClient(follow_redirects=True,headers=headers) as client:
        while True:
            await sync_universe(client)
            await asyncio.sleep(120)

async def fetch_quote(client, sem, symbol):
    async with sem:
        # The 1m endpoint can be empty outside the session; daily bars are a
        # clearly labelled fallback, not a claim of live market data.
        for interval,window in (("1m","1d"),("1d","5d")):
            try:
                r=await client.get(YAHOO.format(symbol=symbol),params={"range":window,"interval":interval,"includePrePost":"true","events":"history"})
                r.raise_for_status()
                result=(r.json().get("chart",{}).get("result") or [None])[0]
                if not result:continue
                ts=result.get("timestamp") or []
                q=((result.get("indicators") or {}).get("quote") or [{}])[0]
                closes=q.get("close") or []
                valid=[(int(t),i,float(closes[i])) for i,t in enumerate(ts) if i<len(closes) and closes[i] is not None and float(closes[i])>0]
                if not valid:continue
                t,idx,p=max(valid,key=lambda z:z[0])
                # Daily fallback must use the last session only, not the whole range.
                if interval=="1d":
                    hi=float(q["high"][idx]) if q.get("high") and q["high"][idx] is not None else p
                    lo=float(q["low"][idx]) if q.get("low") and q["low"][idx] is not None else p
                else:
                    hi=max([float(v) for v in (q.get("high") or []) if v is not None and float(v)>0] or [p])
                    lo=min([float(v) for v in (q.get("low") or []) if v is not None and float(v)>0] or [p])
                # Only a verified chart reference is used for the +25% alert.
                meta=result.get("meta") or {}
                reference=meta.get("chartPreviousClose") or meta.get("previousClose")
                if interval=="1d" and len(valid)>=2:
                    earlier=[z for z in valid if z[0]<t]
                    if earlier: reference=max(earlier,key=lambda z:z[0])[2]
                try: reference=float(reference) if reference is not None else None
                except (TypeError,ValueError): reference=None
                if reference is not None and reference<=0: reference=None
                return symbol,{"symbol":symbol,"price":p,"day_high":hi,"day_low":lo,
                    "previous_close":reference,
                    "short_name":meta.get("shortName") or meta.get("longName"),
                    "sparkline":[valid[round(i*(len(valid)-1)/(min(36,len(valid))-1))][2] for i in range(min(36,len(valid)))] if len(valid)>1 else [p],
                    "sparkline_interval":interval,
                    "market_timestamp":datetime.fromtimestamp(t,tz=timezone.utc).isoformat(),
                    "received_at":utcnow().isoformat(),"source":"yahoo_"+interval+("_prepost" if interval=="1m" else "_fallback")}
            except Exception:
                continue
        return symbol,None

async def live_daily_rsi_loop():
    """Refresh today's Daily RSI(14) for every ticker, independent of split history."""
    await asyncio.sleep(12)
    headers={"User-Agent":"Mozilla/5.0 SnipeLab/0.7"}
    limits=httpx.Limits(max_connections=5,max_keepalive_connections=4)
    async with httpx.AsyncClient(timeout=10,follow_redirects=True,headers=headers,limits=limits) as client:
        while True:
            syms=sorted(UNIVERSE)
            sem=asyncio.Semaphore(4)
            async def one(sym):
                async with sem:
                    try:
                        r=await client.get(YAHOO.format(symbol=sym),params={"range":"2y","interval":"1d","includePrePost":"false","events":"history"})
                        r.raise_for_status()
                        result=(r.json().get("chart",{}).get("result") or [None])[0]
                        if not result:return
                        indicators=result.get("indicators") or {}
                        q=(indicators.get("quote") or [{}])[0]
                        tz=ZoneInfo((result.get("meta") or {}).get("exchangeTimezoneName") or "America/New_York")
                        raw_closes=q.get("close") or []
                        observations=[(datetime.fromtimestamp(t,tz).date().isoformat(),raw_closes[i])
                                      for i,t in enumerate(result.get("timestamp") or []) if i<len(raw_closes)]
                        series,repairs=normalized_closes(sym,observations)
                        closes=[v for _,v in series]
                        if len(closes)<15:return
                        value=wilder_rsi(closes)
                        value=round(value,2)
                        # Keep live RSI outside HISTORY. historical_worker replaces history
                        # records during refreshes and used to erase/roll back the live value.
                        LIVE_RSI[sym]={"value":value,"updated_at":utcnow().isoformat(),
                            "method":"Wilder 14 / Yahoo 1d current candle / 2y seed / split-scale validation",
                            "source_repairs":repairs,"bar_count":len(series),
                            "last_bar_date":series[-1][0]}
                        h=HISTORY.setdefault(sym,{})
                        h["rsi_daily"]=value;h["rsi_daily_live"]=value
                        h["rsi_method"]=LIVE_RSI[sym]["method"]
                        h["rsi_source_repairs"]=repairs
                        h["rsi_live_updated_at"]=LIVE_RSI[sym]["updated_at"]
                    except Exception:
                        return
            for pos in range(0,len(syms),20):
                await asyncio.gather(*(one(s) for s in syms[pos:pos+20]))
                await asyncio.sleep(1)
            save_persistent_state()
            await asyncio.sleep(120)

async def delayed_market_start():
    await asyncio.sleep(5)
    await market_loop()

async def market_loop():
    # Scan small chunks so 255 symbols fit comfortably in the 256 MB sandbox.
    headers={"User-Agent":"Mozilla/5.0 QanasWatcher/0.3"}
    limits=httpx.Limits(max_connections=5,max_keepalive_connections=4)
    async with httpx.AsyncClient(timeout=8,follow_redirects=True,headers=headers,limits=limits) as client:
        while True:
            # Keep the scan order fixed while advancing the cursor.
            # Sorting by cache status can permanently skip some symbols.
            syms=sorted(UNIVERSE,key=lambda sym:(sym!="RETO",sym))
            if not syms:
                await asyncio.sleep(10); continue
            cursor=int(STATE["market_cursor"]) % len(syms)
            batch=syms[cursor:cursor+12]
            if len(batch)<12: batch += syms[:12-len(batch)]
            sem=asyncio.Semaphore(4)
            rows=await asyncio.gather(*(fetch_quote(client,sem,s) for s in batch))
            ok=0
            for s,row in rows:
                if row is not None:
                    prior=QUOTES.get(s)
                    # An alert requires a same-session crossing, not an old
                    # cached price or the first observation after a restart.
                    if prior and row.get("previous_close") and prior.get("previous_close"):
                        market_day=str(row.get("market_timestamp") or "")[:10]
                        prior_day=str(prior.get("market_timestamp") or "")[:10]
                        old_pct=(float(prior["price"])/float(prior["previous_close"])-1)*100
                        new_pct=(float(row["price"])/float(row["previous_close"])-1)*100
                        if market_day and market_day==prior_day and old_pct<25<=new_pct:
                            add_event(s,"price_25",f"ارتفع +{new_pct:.1f}%",{"rise_pct":round(new_pct,2),"market_day":market_day})
                    # Never replace a newer cached market quote with an older
                    # daily fallback or delayed provider response.
                    if prior and prior.get("market_timestamp") and row.get("market_timestamp") and row["market_timestamp"]<prior["market_timestamp"]:
                        continue
                    QUOTES[s]=row; ok+=1
            STATE["market_scan_count"]+=1
            STATE["last_market_scan"]=utcnow().isoformat()
            STATE["market_ok"]=ok; STATE["market_failed"]=len(batch)-ok
            STATE["market_total_cached"]=len(QUOTES)
            STATE["last_market_error"]=None if ok else "no quotes returned"
            nxt=(cursor+len(batch)) % len(syms)
            if nxt <= cursor: STATE["market_cycle"]+=1
            STATE["market_cursor"]=nxt
            save_persistent_state()
            await asyncio.sleep(3)

def wilder_rsi_live_from_history(symbol):
    """Return RSI from the dedicated live cache; history worker cannot overwrite it."""
    live=LIVE_RSI.get(symbol) or {}
    if live.get("value") is not None:return live["value"]
    hist=HISTORY.get(symbol) or {}
    return hist.get("rsi_daily_live",hist.get("rsi_daily"))

def readiness_state(meta,q,b,a):
    """Four weighted factors plus mandatory 2-session post-low stability gate."""
    price=float(q["price"])
    hist=HISTORY.get(meta.get("symbol"),{})
    verified=bool(hist.get("verified"))
    prior_low=hist.get("post_split_low") if verified else None
    day_low=float(q.get("day_low") or price)
    new_low=prior_low is not None and day_low<float(prior_low)
    effective_low=min(float(prior_low),day_low) if prior_low is not None else None
    dist=((price/effective_low)-1)*100 if effective_low and effective_low>0 else None
    sessions=0 if new_low else int(hist.get("stability_sessions") or 0)
    # The reference is the highest high across ALL sessions since the
    # reverse split, not just the split day. The touch must occur AFTER
    # that peak: a low recorded before a later high is not proof.
    post_high=hist.get("post_split_high")
    high_date=str(hist.get("post_split_high_date") or "")
    low_date=str(hist.get("post_split_low_date") or "")
    half=float(post_high)/2 if post_high is not None and float(post_high)>0 else None
    historical_touch=bool(verified and high_date and low_date and
                          low_date>=high_date and prior_low is not None and
                          half is not None and float(prior_low)<=half)
    # A new low in today's quote can confirm a touch after a historical peak.
    quote_day=str(q.get("market_timestamp") or "")[:10]
    live_touch=bool(verified and high_date and quote_day>=high_date and
                    half is not None and day_low<=half)
    half_ok=historical_touch or live_touch
    half_rule_current=verified and half is not None and bool(high_date)
    raw_av=b.get("available") if b else None
    try:
        av=float(str(raw_av).replace(",","")) if raw_av is not None else None
        if av is not None and (not 0<=av<float("inf")):av=None
    except (TypeError,ValueError):av=None
    raw_rsi=wilder_rsi_live_from_history(meta.get("symbol"))
    try:
        rsi=float(raw_rsi) if raw_rsi is not None else None
        if rsi is not None and not 0<=rsi<=100:rsi=None
    except (TypeError,ValueError):rsi=None
    av_ok=av is not None and av<15000
    rsi_ok=rsi is not None and rsi<=35
    dist_ok=dist is not None and 0<=dist<=25
    # Weights: borrow 55, daily RSI 20, highest post-split peak half touch 20, low distance 5.
    # Binary score: each of the four conditions earns its entire weight
    # when satisfied, otherwise zero. Stability gates the Ready label only.
    ap=55 if av_ok else 0
    rp=20 if rsi_ok else 0
    dp=5 if dist_ok else 0
    hp=20 if half_ok else 0
    # A missing source is not a failed condition or a zero Available reading.
    complete=verified and half_rule_current and av is not None and rsi is not None and dist is not None
    stable_ok=verified and sessions>=2 and not new_low
    full=bool(complete and av_ok and rsi_ok and half_ok and dist_ok and stable_ok)
    conditions=[("Available أقل من 15K",av_ok,av is not None),
                ("RSI اليومي 35 أو أقل",rsi_ok,rsi is not None),
                ("لمس نصف أعلى قمة بعد التقسيم",half_ok,verified and half_rule_current),
                ("يبعد عن القاع 25% أو أقل",dist_ok,verified and dist is not None),
                ("ثبات جلستين فوق القاع دون كسره",stable_ok,verified)]
    missing=[name for name,ok,known in conditions if not ok and known]
    missing.extend(name+" (بيانات ناقصة)" for name,ok,known in conditions if not known)
    met=sum(bool(ok) for _,ok,known in conditions if known)
    # Near-ready requires 3/4 market factors and at least one stable
    # completed session. A fresh low or zero stability cannot be ready.
    market_met=sum((av_ok,rsi_ok,half_ok,dist_ok))
    shortlist=bool(complete and not full and not new_low and sessions>=1 and market_met>=3)
    pct=round(ap+rp+dp+hp,2) if complete else None
    strengths=[name+" ✓" for name,ok,known in conditions if ok and known]
    return {"full":full,"shortlist":shortlist,"readiness_pct":pct,
        "missing_count":len(missing),"missing":" + ".join(missing) if missing else "مكتمل ✓",
        "strength":" | ".join(strengths),"new_low_today":new_low,
        "effective_low":effective_low,"effective_distance_pct":dist,
        "effective_sessions":sessions,"highest_since_split":hist.get("post_split_high"),
        "half_level":half,"half_reached":half_ok,"split_half_reached":half_ok,
        "readiness_rule_version":10,"score_breakdown":{"available":ap,"rsi":rp,"distance":dp,"half":hp},
        "market_day":str(q.get("market_timestamp") or "")[:10]}

def refresh_analytics():
    now=time.time()
    for sym,meta in UNIVERSE.items():
        q=QUOTES.get(sym); b=BORROW.get(sym); a=ANALYTICS.get(sym,{})
        if not q: continue
        price=float(q["price"]); eff=str(meta.get("effective_date") or "")
        active=bool(eff and eff<=utcnow().date().isoformat())
        trail=TRAIL.setdefault(sym,[]); trail.append((now,price)); trail[:]=[(t,p) for t,p in trail if now-t<=900]
        ignition=None
        old=[z for z in trail if 180<=now-z[0]<=480]
        if old:
            z=min(old,key=lambda z:abs((now-z[0])-300)); pct5=(price/z[1]-1)*100
            ignition={"pct":round(pct5,2),"minutes":round((now-z[0])/60,1),"fresh":3<=pct5<=14.99}
        if not active:
            ANALYTICS[sym]={"symbol":sym,"active":False,"effective_date":eff,"price":price,"ignition":ignition}; continue
        st=readiness_state(meta,q,b,a)
        hist=HISTORY.get(sym,{})
        if hist.get("verified") and b and b.get("available") is not None:
            try:
                av=float(b["available"]);rsi=float(wilder_rsi_live_from_history(sym))
                dist=float(st["effective_distance_pct"]);sessions=int(st["effective_sessions"])
                missing=[name for name,ok in (("الشورت",av<15000),("RSI",rsi<=35),
                    ("نصف القمة",st["half_reached"] is True),("القاع",dist<=25),
                    ("الثبات",sessions>=2)) if not ok]
                stage="ready" if not missing else "radar" if len(missing)<=2 and av<=20000 and rsi<=40 and dist<=35 else "watch"
                memory=RADAR_MEMORY.setdefault(sym,{"timeline":[],"first_radar":None,"first_ready":None})
                prev=memory["timeline"][-1] if memory["timeline"] else None
                if not prev or prev["stage"]!=stage or prev["missing"]!=missing:
                    memory["timeline"].append({"at":utcnow().isoformat(),"stage":stage,"missing":missing,
                        "price":price,"available":av,"rsi":rsi,"distance_pct":dist,"sessions":sessions})
                    memory["timeline"]=memory["timeline"][-80:]
                for name,active in (("radar",stage=="radar"),("ready",stage=="ready")):
                    key="first_"+name
                    if active and not memory[key]:
                        memory[key]={"at":utcnow().isoformat(),"price":price,"high_observed":price,"low_observed":price,"last_observed":price}
                    if memory[key]:
                        rec=memory[key];rec["high_observed"]=max(rec["high_observed"],price)
                        rec["low_observed"]=min(rec["low_observed"],price);rec["last_observed"]=price
                        rec["last_at"]=utcnow().isoformat()
            except (TypeError,ValueError,KeyError,OverflowError):
                pass
        full=st["full"]; was_ready=bool(a.get("ready"))
        ready_at=a.get("ready_at"); ready_price=a.get("ready_price")
        if full and not was_ready:
            ready_at=utcnow().isoformat(); ready_price=price
            ev=ready_event(sym,was_ready,full,price,b.get("available") if b else None)
            if ev:add_event(*ev)
        launched=bool(a.get("launched")); max_rise=a.get("max_rise_pct")
        if ready_price and ready_price>0:
            # Match Qanas: TOP follows the highest observed price after the first qualifying ready moment.
            hi=float(q.get("day_high") or price); rise=(hi/ready_price-1)*100
            max_rise=max(float(max_rise or 0),rise)
            if max_rise>=40 and not launched:
                launched=True; add_event(sym,"launched","Reached +40% after ready",{"rise_pct":round(max_rise,2)})
        if ignition and ignition["fresh"] and not (a.get("ignition") or {}).get("fresh"):
            add_event(sym,"ignition",f"Momentum +{ignition['pct']:.1f}%",ignition)
        ANALYTICS[sym]={"symbol":sym,"active":True,"effective_date":eff,"price":price,
            "post_split_low":hist.get("post_split_low"),"highest_since_split":hist.get("post_split_high"),
            "history_verified":bool(hist.get("verified")),"split_day_high":hist.get("split_day_high"),"split_day_4h_high":hist.get("split_day_4h_high"),"split_day_4h_status":hist.get("split_day_4h_status"),"split_day_open":hist.get("split_day_open"),"rsi_daily":wilder_rsi_live_from_history(sym),
            "top_10_gain_pct":hist.get("top_10_gain_pct"),"top_10_low":hist.get("top_10_low"),"top_10_high":hist.get("top_10_high"),
            "top_10_low_date":hist.get("top_10_low_date"),"top_10_high_date":hist.get("top_10_high_date"),"top_10_verified":bool(hist.get("top_10_verified")),
            "top_10_sessions_since_peak":hist.get("top_10_sessions_since_peak"),
            "top_calculator_version":hist.get("top_calculator_version",0),
            "top_10_source":hist.get("top_10_source"),
            "top_10_provisional":bool(hist.get("top_10_provisional")),
            "half_level":st["half_level"],"half_reached":st["half_reached"],
            "split_half_reached":st["split_half_reached"],
            "readiness_rule_version":st["readiness_rule_version"],
            "score_breakdown":st["score_breakdown"],
            "half_reference_high":hist.get("half_reference_high") or (hist.get("post_split_high") if hist.get("post_split_high_date") and hist.get("post_split_low_date") and hist["post_split_high_date"]<hist["post_split_low_date"] else None),
            "distance_from_low_pct":round((price/hist["post_split_low"]-1)*100,2) if hist.get("post_split_low") else None,
            "stability_sessions":st["effective_sessions"],"effective_low":st["effective_low"],
            "effective_distance_pct":round(st["effective_distance_pct"],2) if st["effective_distance_pct"] is not None else None,
            "effective_sessions":st["effective_sessions"],"new_low_today":st["new_low_today"],
            "available":b.get("available") if b else None,"ctb":b.get("ctb") if b else None,"rebate":b.get("rebate") if b else None,
            "readiness_pct":st["readiness_pct"],"score":st["readiness_pct"],"ready":full,
            "near_ready":st["shortlist"] and not full,"shortlist":st["shortlist"],
            "ready_candidate":(b is not None and b.get("available") is not None and b.get("available")<10000 and hist.get("verified") and st["effective_distance_pct"] is not None and st["effective_distance_pct"]<=10 and st["effective_sessions"]>=4 and not st["new_low_today"] ),
            "missing_count":st["missing_count"],"missing":st["missing"],"strength":st["strength"],
            "ready_at":ready_at,"ready_price":ready_price,"launched":launched,
            "max_rise_pct":round(max_rise,2) if max_rise is not None else None,"rise_pct":round(max_rise,2) if max_rise is not None else None,
            "ignition":ignition,"last_market_day":st["market_day"]}



async def analytics_loop():
    await asyncio.sleep(40)
    while True:
        refresh_analytics(); STATE["analytics_count"]=len(ANALYTICS); STATE["last_analytics"]=utcnow().isoformat(); save_persistent_state()
        await asyncio.sleep(10)


def download_ibkr():
    ftp=ftplib.FTP(timeout=20)
    try:
        ftp.connect(FTP_HOST,21); ftp.login(FTP_USER,FTP_PASSWORD); data=io.BytesIO(); ftp.retrbinary("RETR "+FTP_FILE,data.write)
        return data.getvalue().decode("utf-8",errors="replace")
    finally:
        try: ftp.quit()
        except Exception:
            try: ftp.close()
            except Exception: pass

def parse_ibkr(text):
    out={}
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):continue
        f=[x.strip().strip('"') for x in re.split(r"[|\t]",raw.strip())]
        if len(f)<8 or f[1].upper().strip()!="USD":continue
        sym=f[0].upper().strip()
        try: rebate=float(f[5]); fee=float(f[6]); available=float(f[7].replace(",",""))
        except Exception:continue
        if sym and available>=0:out[sym]={"available":available,"ctb":fee,"rebate":rebate,"source":"IBKR public FTP usa.txt"}
    return out

async def delayed_borrow_start():
    # Let universe and price workers settle first on the 256 MB sandbox.
    await asyncio.sleep(10)
    await borrow_loop()

async def borrow_loop():
    while True:
        try:
            text=await asyncio.wait_for(asyncio.to_thread(download_ibkr),timeout=30)
            rows=parse_ibkr(text); now=utcnow().isoformat(); changed=0
            low_float.update_borrow(rows, now)
            if not rows:raise ValueError("IBKR returned zero valid USD rows; existing readings preserved")
            for sym in list(UNIVERSE):
                new=rows.get(sym)
                if new is None:continue
                new={**new,"received_at":now}; old=BORROW.get(sym)
                for ev in borrow_events(sym,old,new):
                    changed+=1; add_event(*ev)
                BORROW[sym]=new
                history=BORROW_HISTORY.setdefault(sym,[])
                sample={"at":now,"available":new["available"],"ctb":new["ctb"],"rebate":new["rebate"],"source":new["source"]}
                if old and old.get("available") is not None and float(old["available"])>float(new["available"]):
                    q=QUOTES.get(sym) or {}
                    try:px=float(q.get("price"))
                    except (TypeError,ValueError):px=None
                    if px and px>0:sample.update({"old_available":old["available"],"price":px})
                if not history or any(history[-1].get(k)!=sample[k] for k in ("available","ctb","rebate")) or (datetime.fromisoformat(now)-datetime.fromisoformat(history[-1]["at"])).total_seconds()>=3600:
                    history.append(sample)
                cutoff=time.time()-3*86400
                history[:]=[p for p in history if datetime.fromisoformat(p["at"]).timestamp()>=cutoff][-300:]
            STATE["borrow_scan_count"]+=1; STATE["last_borrow_scan"]=now; STATE["borrow_ok"]=sum(1 for s in UNIVERSE if s in rows)
            STATE["borrow_missing"]=max(0,len(UNIVERSE)-STATE["borrow_ok"]); STATE["last_borrow_error"]=None
        except Exception as exc: STATE["last_borrow_error"]=f"{type(exc).__name__}: {str(exc)[:120]}"
        save_persistent_state()
        await asyncio.sleep(300)

async def halt_loop():
    await asyncio.sleep(60)
    url="https://www.nasdaqtrader.com/dynamic/symdir/tradinghalts.txt"
    async with httpx.AsyncClient(timeout=8,follow_redirects=True) as client:
        while True:
            try:
                r=await client.get(url); r.raise_for_status(); fresh={}
                for line in r.text.splitlines():
                    p=line.split("|")
                    if len(p)>=6 and p[0] and p[0]!="Halt Date":
                        sym=p[2].upper().strip()
                        # Nasdaq also lists resumed halts; never call them HALT now.
                        resumed=len(p)>9 and bool(p[9].strip())
                        if sym in UNIVERSE and not resumed:
                            fresh[sym]={"symbol":sym,"reason":p[5],"halt_time":p[1],"halt_date":p[0]}
                for sym,row in fresh.items():
                    key=row["halt_date"]+" "+row["halt_time"]+" "+row["reason"]
                    if HALTS.get(sym,{}).get("_key")!=key:add_event(sym,"halt","توقف التداول الآن · "+row["reason"],row)
                    row["_key"]=key
                HALTS.clear(); HALTS.update(fresh); STATE["last_halt_scan"]=utcnow().isoformat(); STATE["halt_error"]=None
            except Exception as exc:STATE["halt_error"]=f"{type(exc).__name__}: {str(exc)[:100]}"
            save_persistent_state()
            await asyncio.sleep(120)


@app.on_event("startup")
async def startup():
    load_persistent_state()
    low_float.restore()
    asyncio.create_task(watch_journal.worker(_watch_rows))
    asyncio.create_task(market_pulse.worker(_pulse_groups, _pulse_split_dates))
    asyncio.create_task(rebound_hunt.worker(_rebound_candidates, low_float.massive_get))
    asyncio.create_task(economic_calendar.worker())
    asyncio.create_task(hunt.worker(UNIVERSE,HISTORY,QUOTES,BORROW,ANALYTICS,SUPPORT_PATTERN_CACHE))
    asyncio.create_task(quiet_hunt.worker(UNIVERSE,HISTORY,QUOTES,BORROW,_quiet_rsi,SUPPORT_PATTERN_CACHE))
    asyncio.create_task(focus.worker(_focus_rows,_ai_cached_risk,_focus_queue))
    asyncio.create_task(low_float.discovery_worker(UNIVERSE))
    asyncio.create_task(low_float.market_worker(UNIVERSE, fetch_quote))
    asyncio.create_task(opportunities.worker(dashboard_data))
    asyncio.create_task(support_chart_worker(UNIVERSE,HISTORY,QUOTES,BORROW))
    asyncio.create_task(corporate_actions_worker(UNIVERSE, CORPORATE_ACTIONS, STATE, save_persistent_state))
    asyncio.create_task(heartbeat_loop()); asyncio.create_task(universe_loop()); asyncio.create_task(delayed_market_start()); asyncio.create_task(live_daily_rsi_loop()); asyncio.create_task(delayed_borrow_start()); asyncio.create_task(analytics_loop()); asyncio.create_task(finnhub_live_loop()); asyncio.create_task(finnhub_country_loop()); asyncio.create_task(massive_float_loop()); asyncio.create_task(halt_loop()); asyncio.create_task(ai_risk_background_loop()); asyncio.create_task(ai_patterns_background_loop()); asyncio.create_task(historical_worker(UNIVERSE,HISTORY,YAHOO,save_persistent_state))

@app.get("/api/alert-strip")
async def alert_strip_data():
    items=strip_items(EVENTS,quiet_hunt.ALERTS,economic_calendar.snapshot(),utcnow())
    return {"items":rebound_hunt.alerts()[:1]+items}

@app.get("/api/economic-calendar")
async def economic_calendar_data():
    return economic_calendar.snapshot()

@app.get("/")
async def root():
    return {"service":"snipelab-engine","message":"SnipeLab Engine is alive","version":"0.6.0",**STATE,
        "prices_ready":len(QUOTES),"borrow_ready":len(BORROW),"events":len(EVENTS),
        "uptime_seconds":int(time.time()-BOOTED_AT.timestamp()),"storage":storage.status(),
        "endpoints":["/dashboard","/health","/universe","/prices","/borrow","/snapshot","/signals","/ready","/zero-short","/momentum","/top","/halts","/news","/events"]}

DASHBOARD = (Path(__file__).parent / "dashboard.html").read_text("utf-8")

@app.get("/low-float", response_class=HTMLResponse)
async def low_float_page():
    return HTMLResponse((Path(__file__).parent / "low_float.html").read_text("utf-8"))

@app.get("/api/low-float")
async def low_float_data():
    return {**low_float.snapshot(UNIVERSE), "uptime_seconds": int(time.time()-BOOTED_AT.timestamp())}

@app.get("/apple-touch-icon-v3.png")
@app.get("/assets/snipelab-icon-180.png")
@app.get("/apple-touch-icon.png")
@app.get("/apple-touch-icon-precomposed.png")
async def snipelab_app_icon():
    return Response((Path(__file__).parent / "snipelab-icon-180.png").read_bytes(),
                    media_type="image/png", headers={"Cache-Control":"no-cache, must-revalidate"})

@app.get("/snipelab-v3.webmanifest")
async def snipelab_manifest():
    return Response(json.dumps({"id":"/dashboard","name":"SnipeLab","short_name":"SnipeLab","start_url":"/dashboard","scope":"/","display":"standalone","background_color":"#000000","theme_color":"#000000","icons":[{"src":"/apple-touch-icon-v3.png","sizes":"180x180","type":"image/png","purpose":"any"}]}),media_type="application/manifest+json",headers={"Cache-Control":"no-cache, must-revalidate"})

@app.get("/assets/dashboard.css")
async def dashboard_styles():
    return Response(DASHBOARD.split("<style>", 1)[1].split("</style>", 1)[0], media_type="text/css")

@app.get("/assets/low-float.js")
async def low_float_script():
    return Response((Path(__file__).parent / "low_float.js").read_text("utf-8"), media_type="application/javascript")

@app.get("/api/support-chart/{symbol}")
async def support_chart_data(symbol: str):
    symbol = re.sub(r"[^A-Z0-9.-]", "", symbol.upper())[:12]
    if symbol not in UNIVERSE:
        return {"status":"unavailable","candles":[],"error":"symbol not tracked"}
    await load_cached_chart(symbol,HISTORY)
    return support_chart_get(symbol,HISTORY)

@app.get("/dashboard",response_class=HTMLResponse)
async def dashboard(symbol: str = "", section: str = ""):
    # Deep links from Opportunities only; ordinary dashboard remains identical.
    symbol = re.sub(r"[^A-Z0-9.-]", "", symbol.upper())[:12]
    if section=="rebound":
        target=json.dumps(symbol)
        script="<script>window.addEventListener('DOMContentLoaded',()=>{openSection('rebound');const q=document.getElementById('rhQuery');q.value="+target+";q.dispatchEvent(new Event('input'));});</script>"
        return HTMLResponse(DASHBOARD.replace("</body>",script+"</body>"))
    if not symbol:
        if section in {"archive", "ai", "events"}:
            target = json.dumps("pulse" if section == "events" else section)
            script = "<script>openSection(" + target + ");</script>"
            return HTMLResponse(DASHBOARD.replace("</body>", script + "</body>"))
        return HTMLResponse(DASHBOARD)
    ticker = json.dumps(symbol)
    script = """<script>(()=>{const symbol=TICKER;let observer;
function open(){try{if(typeof rows!=='function'||typeof openStockRoom!=='function'||!rows().some(x=>x.symbol===symbol))return false;
if(observer)observer.disconnect();openStockRoom(symbol);return true}catch(e){return false}}
if(!open()){observer=new MutationObserver(open);observer.observe(document.body,{childList:true,subtree:true});setTimeout(()=>observer.disconnect(),120000)}})();</script>""".replace("TICKER", ticker)
    return HTMLResponse(DASHBOARD.replace("</body>", script + "</body>"))

def runtime_resources():
    """Small read-only Linux resource counters; no provider calls or cache copies."""
    result={"chart_cache_count":len(SUPPORT_PATTERN_CACHE),"chart_cache_limit":MAX_CACHED_CHARTS,"chart_summaries":len(SUPPORT_CHART_META),"chart_worker":dict(CHART_WORKER_STATE)}
    try:
        line=next(x for x in Path('/proc/self/status').read_text().splitlines() if x.startswith('VmRSS:'))
        result['process_rss_bytes']=int(line.split()[1])*1024
    except (OSError,ValueError,StopIteration):pass
    for field,path in [('memory_current_bytes','/sys/fs/cgroup/memory.current'),('memory_limit_bytes','/sys/fs/cgroup/memory.max')]:
        try:
            value=Path(path).read_text().strip();result[field]=int(value) if value!='max' else None
        except (OSError,ValueError):pass
    try:
        result['memory_events']={p[0]:int(p[1]) for line in Path('/sys/fs/cgroup/memory.events').read_text().splitlines() if len(p:=line.split())==2}
    except (OSError,ValueError):pass
    return result

@app.get("/health")
async def health():
    last=STATE["heartbeat"]; age=(utcnow()-datetime.fromisoformat(last)).total_seconds() if last else None
    now=utcnow()
    workers={"market":worker_health(now,STATE.get("last_market_scan"),180),"borrow":worker_health(now,STATE.get("last_borrow_scan"),420),"history":worker_health(now,max((v.get("attempted_at","") for v in HISTORY.values()),default=None),900),"analytics":worker_health(now,STATE.get("last_analytics"),120),"halt":worker_health(now,STATE.get("last_halt_scan"),240)}
    return {"ok":bool(last) and age<30,"runtime":runtime_resources(),"heartbeat_age_seconds":age,"workers":workers,"storage":storage.status(),"quotes_cached":len(QUOTES),"history_cached":len(HISTORY),"history_verified":sum(bool(HISTORY.get(sym,{}).get("verified")) for sym in UNIVERSE),"history_failed":sum(bool(HISTORY.get(sym,{}).get("error")) for sym in UNIVERSE),"history_last_attempt":max((v.get("attempted_at","") for v in HISTORY.values()),default=None),**STATE}

@app.get("/api/rsi-status/{symbol}")
async def rsi_status(symbol: str):
    symbol=re.sub(r"[^A-Z0-9.-]","",symbol.upper())[:12]
    return {"build":APP_BUILD,"pid":os.getpid(),"booted_at":BOOTED_AT.isoformat(),
        "alpha_key_present":bool(os.environ.get("ALPHAVANTAGE_API_KEY","").strip()),
        "symbol":symbol,"live":LIVE_RSI.get(symbol),
        "displayed":wilder_rsi_live_from_history(symbol),
        "history":{k:(HISTORY.get(symbol) or {}).get(k) for k in
            ("rsi_daily","rsi_daily_live","rsi_method","rsi_live_updated_at")},
        "worker":{"last_scan":STATE.get("last_rsi_scan"),"ok":STATE.get("rsi_ok"),
            "failed":STATE.get("rsi_failed"),"error":STATE.get("last_rsi_error")}}

@app.get("/api/storage-check")
async def storage_check():
    """Read-only proof of snapshots and startup recovery; does not restart service."""
    try:
        snapshots=storage.snapshot_info()
        error=None
    except Exception as exc:
        snapshots=None; error=f"{type(exc).__name__}: {str(exc)[:120]}"
    return {"booted_at":BOOTED_AT.isoformat(),"uptime_seconds":int(time.time()-BOOTED_AT.timestamp()),
        "restored_from_sqlite":STATE.get("restored_from_sqlite",False),
        "restored_at":STATE.get("restored_at"),"last_state_save":STATE.get("last_state_save"),
        "storage":storage.status(),"snapshots":snapshots,"storage_error":error,
        "counts":{"universe":len(UNIVERSE),"quotes":len(QUOTES),"history":len(HISTORY),"borrow":len(BORROW),"events":len(EVENTS)}}

@app.get("/universe")
async def universe():
    return {"count":len(UNIVERSE),"last_sync":STATE["last_universe_sync"],"source":STATE["universe_source"],"attempts":STATE["universe_attempts"],"error":STATE["universe_error"],"symbols":sorted(UNIVERSE)}

@app.get("/prices")
async def prices():
    return {"source":"yahoo_1m_prepost","last_market_scan":STATE["last_market_scan"],"market_scan_count":STATE["market_scan_count"],
        "ok":STATE["market_ok"],"failed":STATE["market_failed"],"cursor":STATE["market_cursor"],"cycle":STATE["market_cycle"],"universe_count":len(UNIVERSE),"count":len(QUOTES),"quotes":QUOTES}

@app.get("/borrow")
async def borrow():
    return {"source":"IBKR public FTP usa.txt","last_borrow_scan":STATE["last_borrow_scan"],"borrow_scan_count":STATE["borrow_scan_count"],
        "ok":STATE["borrow_ok"],"missing":STATE["borrow_missing"],"error":STATE["last_borrow_error"],"count":len(BORROW),"rows":BORROW}

@app.get("/snapshot")
async def snapshot():
    rows={}
    for sym,meta in UNIVERSE.items():
        rows[sym]={"symbol":sym,"effective_date":meta.get("effective_date"),"price":QUOTES.get(sym),"borrow":BORROW.get(sym),"signal":ANALYTICS.get(sym)}
    return {"generated_at":utcnow().isoformat(),"count":len(rows),"rows":rows}

@app.get("/signals")
async def signals():
    rows=sorted(ANALYTICS.values(),key=lambda x:(x.get("score") or 0),reverse=True)
    return {"generated_at":utcnow().isoformat(),"count":len(rows),"rows":rows}

@app.get("/ready")
async def ready():
    refresh_analytics()
    rows=[x for x in ANALYTICS.values() if x.get("ready")]
    rows.sort(key=lambda x:(x.get("available") is None,x.get("available") or 10**18,-(x.get("score") or 0)))
    return {"count":len(rows),"rows":rows}

@app.get("/zero-short")
async def zero_short():
    rows=[x for x in ANALYTICS.values() if x.get("available") is not None and float(x["available"])==0]
    return {"count":len(rows),"rows":rows}

@app.get("/momentum")
async def momentum():
    rows=[x for x in ANALYTICS.values() if (x.get("ignition") or {}).get("fresh")]
    rows.sort(key=lambda x:(x.get("ignition") or {}).get("pct",0),reverse=True)
    return {"count":len(rows),"rows":rows}

@app.get("/top")
async def top():
    rows=[x for x in ANALYTICS.values() if x.get("top_10_verified") and (x.get("top_10_gain_pct") or 0)>=40]
    rows.sort(key=lambda x:x.get("top_10_gain_pct") or 0,reverse=True)
    return {"count":len(rows),"rows":rows}

def data_freshness(row, timestamp_field, max_age_seconds):
    """Explicit freshness for cached quotes/borrow; no fabricated live claims."""
    stamp=(row or {}).get(timestamp_field)
    if not stamp:
        return {"status":"missing","age_seconds":None,"timestamp":None}
    try:
        parsed=datetime.fromisoformat(stamp.replace("Z","+00:00"))
        age=max(0,int((utcnow()-parsed.astimezone(timezone.utc)).total_seconds()))
        return {"status":"fresh" if age<=max_age_seconds else "stale",
                "age_seconds":age,"timestamp":stamp}
    except (TypeError,ValueError):
        return {"status":"unknown","age_seconds":None,"timestamp":stamp}

@app.get("/api/data-freshness")
async def data_freshness_report():
    """Read-only source coverage and age, without waiting for upstream APIs."""
    quotes={sym:data_freshness(QUOTES.get(sym),"received_at",900) for sym in UNIVERSE}
    borrow={sym:data_freshness(BORROW.get(sym),"received_at",1200) for sym in UNIVERSE}
    def counts(rows):
        return {state:sum(v["status"]==state for v in rows.values())
                for state in ("fresh","stale","missing","unknown")}
    return {"generated_at":utcnow().isoformat(),"universe_count":len(UNIVERSE),
            "quotes":counts(quotes),"borrow":counts(borrow),
            "last_market_scan":STATE["last_market_scan"],
            "last_borrow_scan":STATE["last_borrow_scan"],
            "last_market_error":STATE["last_market_error"],
            "last_borrow_error":STATE["last_borrow_error"],
            "quote_max_age_seconds":900,"borrow_max_age_seconds":1200}

@app.get("/api/radar-memory/{symbol}")
async def radar_memory(symbol: str):
    symbol=re.sub(r"[^A-Z0-9.-]","",symbol.upper())[:12]
    return {"symbol":symbol,"memory":RADAR_MEMORY.get(symbol,{}),"note":"Only observed quotes since feature deployment; not intraday high/low."}

@app.get("/api/lab")
async def signal_lab():
    signals=[]
    for sym,m in RADAR_MEMORY.items():
        for stage in ("radar","ready"):
            rec=m.get("first_"+stage)
            if rec and rec.get("price"):
                base=rec["price"]
                signals.append({"symbol":sym,"stage":stage,**rec,
                    "max_observed_pct":round((rec["high_observed"]/base-1)*100,2),
                    "min_observed_pct":round((rec["low_observed"]/base-1)*100,2)})
    return {"count":len(signals),"signals":sorted(signals,key=lambda x:x["at"],reverse=True)[:200],
        "note":"Observed quote snapshots only, not historical backtest or trades."}

@app.get("/api/borrow-history/{symbol}")
async def borrow_history(symbol: str):
    symbol=re.sub(r"[^A-Z0-9.-]","",symbol.upper())[:12]
    return {"symbol":symbol,"period_days":3,"source":"IBKR public FTP","last_scan":STATE.get("last_borrow_scan"),"scan_error":STATE.get("last_borrow_error"),"last_reading":BORROW.get(symbol),"snapshots":BORROW_HISTORY.get(symbol,[]),"note":"Recording starts after deployment; no invented historical values."}

def _median(values):
    vals=sorted(float(x) for x in values if x is not None)
    if not vals:return None
    n=len(vals);m=n//2
    return vals[m] if n%2 else (vals[m-1]+vals[m])/2

def _num(v):
    try:return float(v) if v is not None else None
    except (TypeError,ValueError):return None

def _historical_hundred_patterns():
    """Verified SnipeLab winner snapshots and their pre-move path."""
    samples=[]
    for sym,memory in RADAR_MEMORY.items():
        timeline=memory.get("timeline") or []
        rec=memory.get("first_radar") or memory.get("first_ready")
        if not timeline or not rec:continue
        start=_num(rec.get("price")); high=_num(rec.get("high_observed"))
        if not start or not high or start<=0 or high/start<2:continue
        states=[]
        for row in timeline:
            if row.get("stage") not in ("radar","ready"):continue
            price=_num(row.get("price"));av=_num(row.get("available"));rsi=_num(row.get("rsi"))
            dist=_num(row.get("distance_pct"));sessions=_num(row.get("sessions"))
            if None in (price,av,rsi,dist,sessions):continue
            states.append({"at":row.get("at"),"price":price,"available":av,"rsi":rsi,
                "distance_pct":dist,"sessions":sessions,"stage":row.get("stage")})
        if not states:continue
        samples.append({"symbol":sym,"gain_pct":round((high/start-1)*100,2),
            "start_price":start,"high_price":high,"states":states[-8:]})
    return samples

def _current_ai_path(sym,a):
    """Current state plus real recent Available trajectory; no fabricated fields."""
    av=_num(a.get("available"));rsi=_num(a.get("rsi_daily"));dist=_num(a.get("effective_distance_pct"));sessions=_num(a.get("effective_sessions"))
    if None in (av,rsi,dist,sessions):return None
    bh=BORROW_HISTORY.get(sym) or []
    avs=[]
    for row in bh[-12:]:
        v=_num(row.get("available"))
        if v is not None:avs.append(v)
    av_drop=None
    if len(avs)>=2 and max(avs[:-1])>0:
        av_drop=max(0.0,(max(avs[:-1])-avs[-1])/max(avs[:-1])*100)
    return {"available":av,"rsi":rsi,"distance_pct":dist,"sessions":sessions,
        "half":bool(a.get("half_reached")),"av_drop_pct":av_drop}

def _state_similarity(cur,hist):
    scales={"available":max(5000.0,hist["available"] or 1),"rsi":18.0,"distance_pct":20.0,"sessions":4.0}
    weights={"available":34.0,"rsi":23.0,"distance_pct":25.0,"sessions":18.0}
    parts={}
    score=0.0
    for k,w in weights.items():
        sim=max(0.0,1.0-abs(cur[k]-hist[k])/scales[k]);parts[k]=round(sim*100,1);score+=w*sim
    return score,parts

_AI_RISK_CACHE={}
_AI_RISK_TARGETS=[]
_AI_RISK_PRIORITY={}
_AI_RISK_WAKE=asyncio.Event()
_AI_CIK_MAP={}
_AI_CIK_AT=0
_AI_FILING_CACHE={}
_AI_RISK_TTL=3600
_AI_RISK_VERSION=3
_AI_PATTERN_CACHE={}

def _ai_readiness_top50():
    """Only AI candidate ordering; core analytics are never changed."""
    ranked=[]
    for sym,a in list(ANALYTICS.items()):
        if not a.get("active") or not a.get("history_verified") or a.get("top_10_verified"):continue
        cur=_current_ai_path(sym,a)
        if not cur:continue
        ranked.append((-(a.get("readiness_pct") or 0),-min(cur["sessions"],4),cur["available"],cur["rsi"],cur["distance_pct"],sym))
    return [r[-1] for r in sorted(ranked)[:50]]

def _ai_window_event(event,today=None):
    today=today or datetime.now(ZoneInfo("America/New_York")).date()
    try:day=date.fromisoformat(str(event.get("date"))[:10])
    except (ValueError,TypeError):return False
    return today-timedelta(days=30)<=day<=today

def _ai_cached_risk(symbol,now=None):
    """Expire old events on every read, including after midnight/restart."""
    now=time.time() if now is None else now
    cached=_AI_RISK_CACHE.get(symbol) or {}
    raw=cached.get("result") or {}
    events=[e for e in raw.get("events",[]) if cached.get("version")==_AI_RISK_VERSION
            and e.get("verified") and e.get("evidence") and _ai_window_event(e)]
    fresh=cached.get("version")==_AI_RISK_VERSION and 0<=now-cached.get("at",0)<_AI_RISK_TTL
    checked=bool(fresh and raw.get("checked"))
    return {**raw,"blocked":bool(events),"checked":checked,"events":events,
            "latest":events[0] if events else None,"status":"blocked" if events else "checked" if checked else "pending",
            "window_days":30,"checked_at":cached.get("checked_at"),"stale":not fresh}

def _ai_risk_kind(text,form=None):
    """Explicit event categories, not general bearish sentiment or forecasts."""
    low=text.lower()
    groups=[("ATM حديث",("at-the-market offering","at the market offering","equity distribution agreement")),
      ("طرح / تمويل حديث",("registered direct offering","public offering","private placement","pricing of its offering","securities purchase agreement")),
      ("تخفيف / إصدار أسهم حديث",("unregistered sales of equity securities","item 3.02","convertible note","convertible preferred","exercise of warrants")),
      ("إفلاس / خطر استمرارية حديث",("bankruptcy petition","files for bankruptcy","filed for bankruptcy","files for chapter 11","filed for chapter 11","substantial doubt about our ability to continue as a going concern")),
      ("قرار شطب حديث",("delisting determination","delisting notice","nasdaq staff determination letter")),
      ("فشل تجربة / رفض تنظيمي معلن",("trial failed","failed to meet its primary","failed to meet the primary","did not meet the primary","complete response letter","fda rejects","fda rejection")),
      ("تعثر / توقف أعمال معلن",("defaults on","defaulted on","ceases operations","cease operations","halts operations"))]
    for kind,terms in groups:
        if any(term in low for term in terms):return kind
    return None

async def _ai_risk_read(client,url,cap=600000):
    """Bound decompressed bytes and request time; no unbounded HTML buffers."""
    data=bytearray()
    async with client.stream("GET",url,timeout=5) as response:
        response.raise_for_status()
        async for chunk in response.aiter_bytes():
            if len(data)+len(chunk)>cap:raise ValueError("risk_document_size_limit")
            data.extend(chunk)
    return bytes(data)

def _ai_html_text(data):
    return BeautifulSoup(data,"html.parser").get_text(" ",strip=True)

async def _ai_sec_risk(client,symbol,today):
    global _AI_CIK_MAP,_AI_CIK_AT
    if not _AI_CIK_MAP or time.time()-_AI_CIK_AT>86400:
        data=await _ai_risk_read(client,"https://www.sec.gov/files/company_tickers.json",4000000)
        mapping=await asyncio.to_thread(json.loads,data)
        _AI_CIK_MAP={str(v.get("ticker","")).upper():int(v["cik_str"]) for v in mapping.values()}
        _AI_CIK_AT=time.time()
    cik=_AI_CIK_MAP.get(symbol)
    if cik is None:return [],False,"sec_cik_not_found"
    data=await _ai_risk_read(client,f"https://data.sec.gov/submissions/CIK{cik:010d}.json",4000000)
    filings=((await asyncio.to_thread(json.loads,data)).get("filings") or {}).get("recent") or {}
    forms=filings.get("form") or [];dates=filings.get("filingDate") or []
    docs=filings.get("primaryDocument") or [];accs=filings.get("accessionNumber") or []
    items=[];found=[];complete=True
    for i,form in enumerate(forms):
        if i>=len(dates):complete=False;continue
        event={"date":str(dates[i])[:10],"form":form,"source":"SEC EDGAR"}
        if not _ai_window_event(event,today):continue
        if i>=len(accs) or i>=len(docs):complete=False;continue
        base=f"https://www.sec.gov/Archives/edgar/data/{cik}/{str(accs[i]).replace('-','')}/"
        event["url"]=base+str(docs[i])
        # Registration alone is a warning, not proof of an executed offering.
        if form in {"8-K","8-K/A","6-K","6-K/A","FWP"} or form.startswith("424B"):
            items.append((base,docs[i],event))
    if found:return found,True,None
    if len(items)>100:complete=False
    for base,primary,event in items[:100]:
        cached_filing=_AI_FILING_CACHE.get(base)
        if cached_filing and cached_filing.get("version")==_AI_RISK_VERSION:
            if cached_filing.get("event"):return [cached_filing["event"]],True,None
            continue
        try:
            names=[primary]
            index=json.loads(await _ai_risk_read(client,base+"index.json",300000))
            extras=[str(x.get("name","")) for x in (index.get("directory") or {}).get("item",[])]
            # Cover + relevant press release/material agreement, never every exhibit.
            names.extend(n for n in extras if n!=primary and n.lower().endswith((".htm",".html"))
                         and re.search(r"(?:ex|exhibit)[-_]?\s*(?:99|10)|(?:press|release)",n,re.I))
            filing_complete=len(names)<=3
            if not filing_complete:complete=False
            for name in names[:3]:
                text=await asyncio.to_thread(_ai_html_text,await _ai_risk_read(client,base+name))
                evidence=dated_risk_evidence(text,date.fromisoformat(event["date"]),today,_ai_risk_kind)
                if evidence:
                    risk_event={**event,**evidence,"url":base+name}
                    _AI_FILING_CACHE[base]={"version":_AI_RISK_VERSION,"date":event["date"],"event":risk_event}
                    return [risk_event],True,None
            if filing_complete:_AI_FILING_CACHE[base]={"version":_AI_RISK_VERSION,"date":event["date"],"event":None}
        except (httpx.HTTPError,ValueError,KeyError):complete=False
    return found,complete,None if complete else "sec_partial_coverage"

async def _ai_news_risk(client,symbol,company,today):
    from xml.etree import ElementTree as ET
    from urllib.parse import quote
    from email.utils import parsedate_to_datetime
    query=f'"{symbol}" stock when:30d'
    if company:query=f'("{symbol}" OR "{company}") stock when:30d'
    url="https://news.google.com/rss/search?q="+quote(query)+"&hl=en-US&gl=US&ceid=US:en"
    raw=await _ai_risk_read(client,url,1000000)
    root=await asyncio.to_thread(ET.fromstring,raw)
    if root.tag!="rss":return [],False,"news_invalid_feed"
    items=root.findall("./channel/item");complete=len(items)<=100;found=[]
    company_key=re.sub(r"\b(?:inc|corp|corporation|ltd|limited|co)\b[.,]?","",company.lower()).strip(" ., ")
    for item in items[:100]:
        try:day=parsedate_to_datetime(item.findtext("pubDate") or "").astimezone(ZoneInfo("America/New_York")).date()
        except (ValueError,TypeError,AttributeError):complete=False;continue
        event={"date":day.isoformat()}
        if not _ai_window_event(event,today):continue
        title=(item.findtext("title") or "").strip()
        # Avoid blocking a ticker because a roundup mentions another company's loss.
        issuer_match=bool(re.search(r"(?<![A-Za-z0-9])"+re.escape(symbol)+r"(?![A-Za-z0-9])",title))
        issuer_match=issuer_match or bool(company_key and len(company_key)>3 and company_key in title.lower())
        if not issuer_match:continue
        # RSS headlines are discovery hints, not official event evidence. SEC
        # documents independently verify exclusion; recycled titles cannot block.
    return found,complete,None if complete else "news_partial_coverage"

async def _ai_scan_risk(symbol):
    today=datetime.now(ZoneInfo("America/New_York")).date()
    result={"events":[],"checked":False,"window_days":30,"coverage":{},"source":"SEC EDGAR verified event evidence"}
    company=(UNIVERSE.get(symbol) or low_float.ROWS.get(symbol) or {}).get("company_name") or (UNIVERSE.get(symbol) or {}).get("name") or ""
    headers={"User-Agent":os.environ.get("SEC_USER_AGENT","SnipeLab research contact@snipelab.app")}
    try:
        async with asyncio.timeout(35):
            async with httpx.AsyncClient(headers=headers,follow_redirects=True,limits=httpx.Limits(max_connections=1,max_keepalive_connections=1)) as client:
                # News first: a dated explicit risk can block even if SEC is unavailable.
                for source,scan in (("news",lambda:_ai_news_risk(client,symbol,company,today)),("sec",lambda:_ai_sec_risk(client,symbol,today))):
                    try:
                        events,complete,error=await scan();result["events"].extend(events)
                        result["coverage"][source]={"complete":complete,"error":error}
                    except (httpx.HTTPError,ValueError,KeyError) as exc:
                        result["coverage"][source]={"complete":False,"error":type(exc).__name__}
    except TimeoutError:result["reason"]="bounded_scan_timeout"
    result["events"]=sorted([e for e in result["events"] if _ai_window_event(e,today)],key=lambda e:e["date"],reverse=True)[:10]
    result["blocked"]=bool(result["events"])
    result["checked"]=all(result["coverage"].get(s,{}).get("complete") for s in ("news","sec"))
    return result

async def ai_risk_background_loop():
    """One bounded scan at a time, durable cache and independent retry scheduling."""
    global _AI_CIK_MAP,_AI_CIK_AT,_AI_RISK_TARGETS
    try:
        saved=(await asyncio.to_thread(storage.load,("ai_risk_v2",))).get("ai_risk_v2") or {}
        _AI_RISK_CACHE.update({k:v for k,v in (saved.get("entries") or {}).items()
                               if v.get("version")==_AI_RISK_VERSION})
        _AI_FILING_CACHE.update({k:v for k,v in (saved.get("filings") or {}).items()
                                 if v.get("version")==_AI_RISK_VERSION and _ai_window_event(v)})
        _AI_CIK_MAP=saved.get("ciks") or {};_AI_CIK_AT=saved.get("cik_at") or 0
    except Exception:pass
    await asyncio.sleep(3)
    while True:
        try:
            now=time.time();_AI_RISK_TARGETS=_ai_readiness_top50()
            targets=list(dict.fromkeys(list(_AI_RISK_PRIORITY)+_AI_RISK_TARGETS))[:60]
            due=[s for s in targets if (_AI_RISK_CACHE.get(s) or {}).get("version")!=_AI_RISK_VERSION
                 or (_AI_RISK_CACHE.get(s) or {}).get("retry_at",0)<=now]
            due.sort(key=lambda s:(_AI_RISK_CACHE.get(s) or {}).get("at",0))
            if not due:
                _AI_RISK_WAKE.clear()
                try:await asyncio.wait_for(_AI_RISK_WAKE.wait(),timeout=15)
                except TimeoutError:pass
                continue
            sym=due[0];_AI_RISK_PRIORITY.pop(sym,None)
            STATE["ai_risk_worker"]={"state":"scanning","symbol":sym,"at":utcnow().isoformat()}
            result=await _ai_scan_risk(sym);now=time.time()
            known=_ai_cached_risk(sym)["events"]
            events={str(e.get("url"))+"|"+e["date"]+"|"+e["kind"]:e for e in known+result["events"]}
            result["events"]=sorted(events.values(),key=lambda e:e["date"],reverse=True)[:10]
            result["blocked"]=bool(result["events"])
            # Failed sources retry later; never turn a failed read into a clean pass.
            _AI_RISK_CACHE[sym]={"version":_AI_RISK_VERSION,"at":now,"checked_at":utcnow().isoformat(),
                                 "retry_at":now+(_AI_RISK_TTL if result["checked"] or result["blocked"] else 180),"result":result}
            for key in list(_AI_FILING_CACHE):
                if not _ai_window_event(_AI_FILING_CACHE[key]):_AI_FILING_CACHE.pop(key,None)
            snapshot={"entries":dict(_AI_RISK_CACHE),"ciks":_AI_CIK_MAP,"cik_at":_AI_CIK_AT,"filings":dict(_AI_FILING_CACHE)}
            await asyncio.to_thread(storage.save,{"ai_risk_v2":snapshot})
            STATE["ai_risk_worker"]={"state":"idle","last_symbol":sym,"at":utcnow().isoformat()}
        except Exception as exc:
            STATE["ai_risk_worker"]={"state":"error","reason":type(exc).__name__,"at":utcnow().isoformat()}
        await asyncio.sleep(4)

@app.get("/api/ai-risk/{symbol}")
async def ai_risk(symbol: str):
    symbol=re.sub(r"[^A-Z0-9.-]","",symbol.upper())[:12]
    if symbol not in UNIVERSE and symbol not in low_float.ROWS:return {"symbol":symbol,"checked":False,"blocked":False,"reason":"symbol_not_tracked"}
    risk=_ai_cached_risk(symbol)
    if not risk["checked"] and len(_AI_RISK_PRIORITY)<50:
        _AI_RISK_PRIORITY[symbol]=time.time();_AI_RISK_WAKE.set()
    return {"symbol":symbol,**risk}

def _ai_compute_candidates(winners,current):
    """Top 5 current stocks matched to the closest real pre-100% historical state."""
    picks=[]
    for sym,cur,price in current:
        best=None
        for winner in winners:
            if winner["symbol"]==sym:continue
            for idx,state in enumerate(winner["states"]):
                raw,parts=_state_similarity(cur,state)
                # Small path bonus: falling Available resembles the drying-up path,
                # while half-level completion is an existing SnipeLab confirmation.
                bonus=min(5.0,(cur.get("av_drop_pct") or 0)/20.0)+(3.0 if cur["half"] else 0.0)
                score=min(100.0,raw+bonus)
                candidate=(score,winner,idx,state,parts)
                if best is None or score>best[0]:best=candidate
        reasons=[]
        if cur["available"]<15000:reasons.append("Available منخفض")
        if (cur.get("av_drop_pct") or 0)>=50:reasons.append("Available هبط بقوة")
        if cur["rsi"]<=35:reasons.append("RSI منخفض")
        if cur["distance_pct"]<=25:reasons.append("قريب من الدعم")
        if cur["sessions"]>=2:reasons.append("ثبات")
        if cur["half"]:reasons.append("حقق نصف القمة")
        if best:
            score,w,idx,state,parts=best
            comparison=[
                f"Available {int(cur['available']):,} مقابل {int(state['available']):,}",
                f"RSI {cur['rsi']:.1f} مقابل {state['rsi']:.1f}",
                f"عن الدعم {cur['distance_pct']:.1f}% مقابل {state['distance_pct']:.1f}%",
                f"الثبات {int(cur['sessions'])} مقابل {int(state['sessions'])}"]
            picks.append({"symbol":sym,"score":round(score,1),"price":price,
                **cur,"reasons":reasons,"comparison":comparison,"method":"trajectory_similarity",
                "historical_match":{"symbol":w["symbol"],"gain_pct":w["gain_pct"],
                    "matched_at":state.get("at"),"matched_stage":state.get("stage"),
                    "path_position":idx+1,"path_states":len(w["states"]),"components":parts}})
        elif not winners:
            # No fake similarity percentage before real winner memory exists.
            provisional=(40 if cur["available"]<15000 else max(0,40*(1-(cur["available"]-15000)/30000))) + \
                (25 if cur["rsi"]<=35 else max(0,25*(1-(cur["rsi"]-35)/25))) + \
                (25 if cur["distance_pct"]<=25 else max(0,25*(1-(cur["distance_pct"]-25)/35))) + min(10,max(0,cur["sessions"]/4*10))
            picks.append({"symbol":sym,"score":round(min(100,max(0,provisional)),1),"price":price,
                **cur,"reasons":reasons,"comparison":["لا توجد بعد حالة +100% موثقة كافية للمطابقة."],
                "method":"provisional_rules","historical_match":None})
    picks.sort(key=lambda x:(x["method"]!="trajectory_similarity",-x["score"],x["available"],x["rsi"]))
    return {"generated_at":utcnow().isoformat(),"winner_samples":len(winners),"method":"trajectory_similarity" if winners else "provisional_rules","candidates":picks[:50]}

async def ai_patterns_background_loop():
    global _AI_PATTERN_CACHE
    await asyncio.sleep(3)
    while True:
        try:
            winners=_historical_hundred_patterns()
            current=[(s,_current_ai_path(s,ANALYTICS[s]),(QUOTES.get(s) or {}).get("price")) for s in _ai_readiness_top50()]
            # Detached small snapshots: scoring cannot hold the HTTP event loop.
            _AI_PATTERN_CACHE=await asyncio.to_thread(_ai_compute_candidates,winners,current)
        except Exception as exc:STATE["ai_pattern_error"]=type(exc).__name__
        await asyncio.sleep(15)

@app.get("/api/ai-patterns")
async def ai_patterns():
    snapshot=_AI_PATTERN_CACHE
    shortlist=snapshot.get("candidates",[])
    clean=[];excluded=[];pending=[]
    for x in shortlist:
        risk=_ai_cached_risk(x["symbol"])
        if risk["blocked"]:
            excluded.append({"symbol":x["symbol"],"reason":risk["latest"],"score_before_gate":x["score"]});continue
        if not risk["checked"]:
            pending.append(x["symbol"]);continue
        clean.append({**x,"risk_checked_at":risk.get("checked_at")})
    return {"generated_at":snapshot.get("generated_at"),"winner_samples":snapshot.get("winner_samples",0),
        "method":snapshot.get("method","provisional_rules"),"picks":clean[:5],
        "excluded_recent_risk":excluded,"risk_pending":pending,"candidate_count":len(shortlist),
        "status":"ready" if clean else "screening" if pending or not snapshot else "no_eligible",
        "risk_gate":{"window_days":30,"source":"SEC EDGAR verified event evidence","mode":"durable_bounded_background", "checked_count":len(clean),"pending_count":len(pending)},
        "note":"تشابه مع لقطات فعلية قبل +100%؛ ليس توقعًا أو ضمانًا. فحص آخر 30 يومًا يستبعد أحداث الطرح والتخفيف والإفلاس والشطب والفشل التنظيمي المثبتة في إفصاحات SEC بتاريخ الحدث. ذكر التمويل القديم أو التسجيل وحده أو عناوين الأخبار وحدها لا يثبت حدثًا جديدًا. السهم ناقص الفحص لا يدخل الاختيارات. الأخبار العامة أو توقعات الهبوط ليست سبب استبعاد، ولا توجد ضمانة لتغطية كل الأخبار."}

@app.get("/api/fundamentals-status")
async def fundamentals_status():
    return {"market_cap_count":sum((v or {}).get("market_cap") is not None for v in FUNDAMENTALS.values()),"free_float_count":sum((v or {}).get("free_float") is not None for v in FUNDAMENTALS.values()),"tracked":len(FUNDAMENTALS),"massive":{k:v for k,v in FUNDAMENTALS_STATUS.items() if k.startswith("massive")}}

@app.get("/api/dashboard")
async def dashboard_data():
    # Dashboard must be read-only. Recomputing the entire universe inside
    # the HTTP handler can raise on a single malformed quote and cause 500.
    # The background analytics worker owns refreshes.
    rows={}
    for sym,meta in UNIVERSE.items():
        h=HISTORY.get(sym,{})
        signal={**(ANALYTICS.get(sym) or {}),
            "quote_freshness":data_freshness(QUOTES.get(sym),"received_at",900),
            "borrow_freshness":data_freshness(BORROW.get(sym),"received_at",1200),
            "history_verified":bool(h.get("verified")),
            "post_split_low":h.get("post_split_low"),
            "highest_since_split":h.get("post_split_high"),
            "split_day_high":h.get("split_day_high"),
            "split_day_4h_high":h.get("split_day_4h_high"),
            "split_day_4h_status":h.get("split_day_4h_status"),
            "split_day_open":h.get("split_day_open"),
            "post_split_high_date":h.get("post_split_high_date"),
            "post_split_low_date":h.get("post_split_low_date"),
            "quality_warnings":h.get("quality_warnings",[]),
            "extended_history_complete":h.get("extended_history_complete",False),
            "rsi_daily":wilder_rsi_live_from_history(sym),
            "top_10_gain_pct":h.get("top_10_gain_pct"),
            "top_10_low":h.get("top_10_low"),
            "top_10_high":h.get("top_10_high"),
            "top_10_low_date":h.get("top_10_low_date"),
            "top_10_high_date":h.get("top_10_high_date"),
            "top_10_verified":bool(h.get("top_10_verified")),
            "top_10_sessions_since_peak":h.get("top_10_sessions_since_peak"),
            "top_calculator_version":h.get("top_calculator_version",0),
            "top_10_source":h.get("top_10_source"),
            "top_10_provisional":bool(h.get("top_10_provisional")),
            "surge70_verified":bool(h.get("surge70_verified")),
            "surge70_gain_pct":h.get("surge70_gain_pct"),
            "surge70_peak_date":h.get("surge70_peak_date"),
            "surge70_sessions_since_peak":h.get("surge70_sessions_since_peak"),
            "history_status":h.get("error") or ("verified" if h.get("verified") else "pending")}
        signal.update(support_retest_signal(sym,HISTORY))
        # A same-day live rise is a separate, explicitly provisional measure:
        # never mix it silently with the completed-session low-to-high TOP.
        q=QUOTES.get(sym) or {}
        try:
            from zoneinfo import ZoneInfo
            market_day=datetime.fromisoformat(q["market_timestamp"].replace("Z","+00:00")).astimezone(ZoneInfo("America/New_York")).date()
            received=datetime.fromisoformat(q["received_at"].replace("Z","+00:00"))
            reference=float(q["previous_close"])
            high=float(q["day_high"])
            quote_current=(utcnow()-received).total_seconds()<=900
            if (reference>0 and high>=reference and quote_current
                    and market_day==utcnow().astimezone(ZoneInfo("America/New_York")).date()
                    and h.get("verified")):
                signal["live_day_rise_pct"]=round((high/reference-1)*100,2)
                signal["live_day_rise_source"]="previous_close_to_day_high"
                signal["live_day_rise_provisional"]=True
        except (KeyError,TypeError,ValueError,OverflowError,ZeroDivisionError):
            pass
        rows[sym]={"symbol":sym,"corporate_actions":upcoming_actions(CORPORATE_ACTIONS,sym),"company_name":meta.get("company_name") or meta.get("name") or (QUOTES.get(sym) or {}).get("short_name"),"effective_date":meta.get("effective_date"),"country":(FINNHUB_COUNTRIES.get(sym) or {}).get("country"),"country_source":(FINNHUB_COUNTRIES.get(sym) or {}).get("source"),"market_cap":(FUNDAMENTALS.get(sym) or {}).get("market_cap"),"market_cap_source":(FUNDAMENTALS.get(sym) or {}).get("market_cap_source"),"free_float":(FUNDAMENTALS.get(sym) or {}).get("free_float"),"free_float_source":(FUNDAMENTALS.get(sym) or {}).get("free_float_source"),"price":QUOTES.get(sym),"borrow":BORROW.get(sym),"borrow_history":BORROW_HISTORY.get(sym,[])[-12:],"signal":signal}
    relevant_kinds={"price_25","halt","available_10k","available_zero","ready"}
    important_events=[e for e in EVENTS if e.get("kind") in relevant_kinds]
    return {"server_time":utcnow().isoformat(),"uptime_seconds":int(time.time()-BOOTED_AT.timestamp()),"storage":storage.status(),"history_count":sum(bool(HISTORY.get(sym,{}).get("verified")) for sym in UNIVERSE),"history_pending":sum(1 for sym in UNIVERSE if not HISTORY.get(sym,{}).get("verified")),"health":{"ok":STATE.get("status")=="running","heartbeat":STATE.get("heartbeat"),"universe_count":len(UNIVERSE),"price_count":len(QUOTES),"borrow_count":len(BORROW),"analytics_count":len(ANALYTICS)},"rows":rows,"events":important_events[:40],"rebound_alerts":rebound_hunt.alerts(),"halts":HALTS,"news":NEWS}

@app.get("/halts")
async def halts():
    return {"last_scan":STATE["last_halt_scan"],"error":STATE["halt_error"],"count":len(HALTS),"rows":HALTS}

@app.get("/news")
async def news():
    return {"last_scan":STATE["last_news_scan"],"error":STATE["news_error"],"count":len(NEWS),"rows":NEWS}

@app.get("/events")
async def events():
    return {"count":len(EVENTS),"events":EVENTS}

# Independent per-ticker RSS cache; no dependency on the disabled legacy site.
_NEWS_CACHE = {}
_NEWS_INFLIGHT = {}
_NEWS_TTL = 1800

@app.get("/api/news/{symbol}")
async def ticker_news(symbol: str):
    """Source-backed headlines, optional Arabic summary when an AI key is configured."""
    from xml.etree import ElementTree as ET
    from urllib.parse import quote
    from email.utils import parsedate_to_datetime
    symbol = re.sub(r"[^A-Z0-9.-]", "", symbol.upper())[:12]
    if not symbol or symbol not in UNIVERSE:
        return {"symbol":symbol,"items":[],"message":"الرمز غير موجود في قائمة الأسهم الحالية."}
    cached = _NEWS_CACHE.get(symbol)
    if cached and time.time()-cached["at"] < _NEWS_TTL:
        return cached["result"]
    if symbol in _NEWS_INFLIGHT:
        try:
            return await asyncio.wait_for(asyncio.shield(_NEWS_INFLIGHT[symbol]),timeout=12)
        except (asyncio.TimeoutError,Exception):
            return cached["result"] if cached else {"symbol":symbol,"items":[],"message":"الأخبار قيد التحديث."}
    async def gather():
        items=[]
        try:
            query=quote(f'"{symbol}" stock NASDAQ OR NYSE when:7d')
            url=f"https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
            async with httpx.AsyncClient(timeout=8,follow_redirects=True) as client:
                response=await client.get(url,headers={"User-Agent":"SnipeLab/2.0 news reader"})
                response.raise_for_status()
            root=ET.fromstring(response.content)
            for item in root.findall("./channel/item")[:5]:
                title=(item.findtext("title") or "").strip()
                link=(item.findtext("link") or "").strip()
                if not title or not link.startswith("https://"):continue
                published=item.findtext("pubDate") or ""
                try:published=parsedate_to_datetime(published).astimezone(timezone.utc).isoformat()
                except (ValueError,TypeError):pass
                source_node=item.find("source")
                source=source_node.text if source_node is not None else "Google News"
                items.append({"title":title,"url":link,"source":source,
                              "published_at":published,"sentiment":None,"summary_ar":None})
            # No inferred Arabic summaries or sentiment from untranslated titles.
            # An optional key enables a grounded summary of ONLY the retrieved titles.
            key=os.environ.get("OPENAI_API_KEY")
            if items and key:
                try:
                    headlines=[{"title":x["title"],"source":x["source"],"date":x["published_at"]} for x in items[:3]]
                    request={"model":os.environ.get("SNIPELAB_NEWS_MODEL","gpt-4o-mini"),
                             "response_format":{"type":"json_object"},
                             "temperature":0,
                             "messages":[{"role":"system","content":"Summarize ONLY the supplied news headlines in concise Arabic. Return JSON with summary_ar (string, maximum 60 Arabic words) and sentiment (positive, negative, neutral). If headlines lack enough information to classify, use neutral. Do not invent events, numbers, facts or investment advice. Distinguish headlines from verified company announcements."},
                                         {"role":"user","content":json.dumps(headlines,ensure_ascii=False)}]}
                    async with httpx.AsyncClient(timeout=12) as client:
                        result=await client.post("https://api.openai.com/v1/chat/completions",
                            headers={"Authorization":"Bearer "+key},json=request)
                        result.raise_for_status()
                    parsed=json.loads(result.json()["choices"][0]["message"]["content"])
                    tone=parsed.get("sentiment")
                    if tone not in ("positive","negative","neutral"):tone=None
                    summary=str(parsed.get("summary_ar") or "").strip()[:600]
                    if summary:
                        items[0]["summary_ar"]=summary
                        items[0]["sentiment"]=tone
                except Exception:
                    pass  # Preserve sourced headlines without inventing a summary.
            message=("أخبار من مصادر منشورة. التصنيف الآلي للعنوان لا يُعد توصية تداول."
                     if any(x.get("summary_ar") for x in items)
                     else "عناوين من مصادر منشورة؛ الملخص العربي والتصنيف غير متاحين حالياً.")
            result={"symbol":symbol,"items":items,"message":message}
        except Exception as exc:
            result={"symbol":symbol,"items":cached["result"]["items"] if cached else [],
                    "message":"تعذر تحديث الأخبار من المصدر؛ قد تكون النتائج السابقة قديمة.",
                    "error":type(exc).__name__}
        _NEWS_CACHE[symbol]={"at":time.time(),"result":result}
        return result
    task=asyncio.create_task(gather())
    _NEWS_INFLIGHT[symbol]=task
    try:return await task
    finally:_NEWS_INFLIGHT.pop(symbol,None)

_ARCHIVE_SPLIT_CACHE = {}

@app.get("/api/archive-splits/{symbol}")
async def archive_splits(symbol: str):
    """On-demand archive step: split history + bounded post-split moves. No background worker."""
    symbol=re.sub(r"[^A-Z0-9.-]","",symbol.upper())[:12]
    if not symbol:return {"symbol":symbol,"splits":[],"reverse_split_count":0,"error":"invalid symbol"}
    cached=_ARCHIVE_SPLIT_CACHE.get(symbol)
    if cached and cached.get("version")==_ARCHIVE_DEEP_VERSION and time.time()-cached["at"]<86400:return cached["result"]
    result={"symbol":symbol,"splits":[],"reverse_split_count":0,"source":"Yahoo chart split events",
            "last_strong_move":None}
    try:
        async with httpx.AsyncClient(timeout=7,follow_redirects=True,
            limits=httpx.Limits(max_connections=2,max_keepalive_connections=1),
            headers={"User-Agent":"Mozilla/5.0 SnipeLab archive"}) as client:
            r=await client.get(YAHOO.format(symbol=symbol),
                params={"range":"10y","interval":"1d","events":"splits","includePrePost":"false"})
            r.raise_for_status()
            chart=(r.json().get("chart",{}).get("result") or [None])[0]
            events=((chart or {}).get("events") or {}).get("splits") or {}
            ts=(chart or {}).get("timestamp") or []
            q=(((chart or {}).get("indicators") or {}).get("quote") or [{}])[0]
            bars=[]
            for i,t in enumerate(ts):
                try:
                    lo=float(q["low"][i]);hi=float(q["high"][i])
                    if lo>0 and hi>=lo:
                        bars.append({"date":datetime.fromtimestamp(int(t),timezone.utc).date().isoformat(),
                                     "low":lo,"high":hi})
                except (TypeError,ValueError,IndexError):
                    continue
            rows=[]
            for ev in events.values():
                raw=ev.get("splitRatio")
                if not raw and ev.get("numerator") and ev.get("denominator"):
                    raw=f'{ev.get("numerator")}:{ev.get("denominator")}'
                try:
                    a,b=[float(x) for x in re.split(r"[:/]",str(raw))[:2]]
                except Exception:
                    a=b=None
                d=datetime.fromtimestamp(int(ev.get("date")),timezone.utc).date().isoformat() if ev.get("date") else None
                rows.append({"date":d,"ratio":raw,"reverse":bool(a and b and a<b)})
            rows.sort(key=lambda x:x.get("date") or "")
            reverse=[x for x in rows if x.get("reverse")]
            # For every reverse split: split-day range and strongest low->later-high move
            # within the first 10 trading sessions. This bounded scan keeps the endpoint light.
            for sp in reverse:
                cut=next((i for i,b in enumerate(bars) if b["date"]>=sp["date"]),None)
                if cut is None:continue
                window=bars[cut:min(len(bars),cut+10)]
                if not window:continue
                day=window[0]
                sp["split_day_range_pct"]=round((day["high"]/day["low"]-1)*100,2) if day["low"]>0 else None
                sp["split_day_low"]=round(day["low"],6);sp["split_day_high"]=round(day["high"],6)
                best=None
                for li in range(len(window)):
                    low=window[li]["low"]
                    for hi in range(li,len(window)):
                        high=window[hi]["high"]
                        if low<=0 or high<=low:continue
                        gain=round((high/low-1)*100,2)
                        cand={"gain_pct":gain,"low":round(low,6),"high":round(high,6),
                              "low_date":window[li]["date"],"high_date":window[hi]["date"],
                              "sessions":hi-li,"same_day":hi==li}
                        if best is None or gain>best["gain_pct"]:best=cand
                sp["best_10_session_move"]=best
            # Latest strong move: >=100% low->later-high within 10 trading sessions.
            latest=None
            for li in range(len(bars)):
                low=bars[li]["low"]
                for hi in range(li+1,min(len(bars),li+11)):
                    high=bars[hi]["high"]
                    if low>0 and high/low>=2:
                        cand={"gain_pct":round((high/low-1)*100,2),"low":round(low,6),"high":round(high,6),
                              "low_date":bars[li]["date"],"high_date":bars[hi]["date"],"sessions":hi-li}
                        if latest is None or (cand["high_date"],cand["gain_pct"])>(latest["high_date"],latest["gain_pct"]):
                            latest=cand
            result["splits"]=rows
            result["reverse_split_count"]=len(reverse)
            result["last_strong_move"]=latest
            result["strong_move_rule"]="آخر حركة +100% أو أكثر من قاع جلسة إلى قمة جلسة لاحقة خلال 10 جلسات تداول"
    except Exception as exc:
        result["error"]=type(exc).__name__
        meta=UNIVERSE.get(symbol) or {}
        if meta.get("effective_date"):
            result["splits"]=[{"date":meta.get("effective_date"),"ratio":meta.get("ratio"),"reverse":True,"fallback":True}]
            result["reverse_split_count"]=1
            result["source"]="SnipeLab current split fallback"
    _ARCHIVE_SPLIT_CACHE[symbol]={"at":time.time(),"result":result}
    return result

_ARCHIVE_DEEP_CACHE={}
_ARCHIVE_DEEP_VERSION=2
_ARCHIVE_DEEP_LOCK=asyncio.Semaphore(1)

@app.get("/api/archive-deep/{symbol}")
async def archive_deep(symbol: str):
    """Run heavy archive research in a separate subprocess so live market workers stay responsive."""
    symbol=re.sub(r"[^A-Z0-9.-]","",symbol.upper())[:12]
    if not symbol:return {"symbol":symbol,"error":"invalid symbol"}
    cached=_ARCHIVE_DEEP_CACHE.get(symbol)
    if cached and cached.get("version")==_ARCHIVE_DEEP_VERSION and time.time()-cached["at"]<86400:return cached["result"]
    worker=Path(__file__).parent/"archive_worker.py"
    if not worker.exists():return {"symbol":symbol,"error":"archive worker missing"}
    async with _ARCHIVE_DEEP_LOCK:
        cached=_ARCHIVE_DEEP_CACHE.get(symbol)
        if cached and time.time()-cached["at"]<86400:return cached["result"]
        try:
            proc=await asyncio.create_subprocess_exec(
                sys.executable,str(worker),symbol,
                stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
            out,err=await asyncio.wait_for(proc.communicate(),timeout=35)
            if proc.returncode!=0:
                return {"symbol":symbol,"error":"archive worker failed","detail":err.decode("utf-8","replace")[-500:]}
            result=json.loads(out.decode("utf-8","replace"))
            _ARCHIVE_DEEP_CACHE[symbol]={"at":time.time(),"version":_ARCHIVE_DEEP_VERSION,"result":result}
            return result
        except asyncio.TimeoutError:
            try: proc.kill()
            except Exception: pass
            return {"symbol":symbol,"error":"archive timeout","message":"الأرشيف العميق أخذ وقتًا أطول من الحد؛ بيانات القنص الأساسية لم تتأثر."}
        except Exception as exc:
            return {"symbol":symbol,"error":type(exc).__name__,"message":"تعذر تشغيل الأرشيف العميق."}

@app.get("/api/history-coverage")
async def history_coverage():
    """Every discovered split and the four requested metrics, with provenance."""
    rows=[]
    for sym,meta in sorted(UNIVERSE.items()):
        h=HISTORY.get(sym) or {}
        if not meta.get("effective_date"):continue
        valid=h.get("verified") and h.get("effective_date")==meta["effective_date"]
        fields={"split_day_open":h.get("split_day_open") if valid else None,
                "split_day_4h_high":h.get("split_day_4h_high") if valid else None,
                "post_split_high":h.get("post_split_high") if valid else None,
                "post_split_high_date":h.get("post_split_high_date") if valid else None,
                "post_split_low":h.get("post_split_low") if valid else None,
                "post_split_low_date":h.get("post_split_low_date") if valid else None}
        missing=[key for key in ("split_day_open","split_day_4h_high","post_split_high","post_split_low") if fields[key] is None]
        warnings=h.get("quality_warnings",[])
        if not valid or missing:audit_status="pending"
        elif any(w in warnings for w in ("invalid_extrema","rolling_extrema_inconsistent")):audit_status="inconsistent"
        elif warnings or not h.get("extended_history_complete",False):audit_status="needs_validation"
        else:audit_status="verified"
        rows.append({"symbol":sym,"audit_status":audit_status,"effective_date":meta["effective_date"],
            "ratio":meta.get("ratio"),"split_source":meta.get("source"),
            **fields,"complete":not missing,"missing":missing,
            "quality_warnings":h.get("quality_warnings",[]),
            "extended_history_complete":h.get("extended_history_complete",False),
            "split_day_4h_status":h.get("split_day_4h_status"),
            "last_attempt":h.get("attempted_at"),"error":h.get("error")})
    return {"generated_at":utcnow().isoformat(),"total":len(rows),
            "four_fields_complete":sum(x["complete"] for x in rows),
            "pending":sum(not x["complete"] for x in rows),
            "quality_flagged":sum(bool(x["quality_warnings"]) for x in rows),
            "needs_validation":sum(x["audit_status"]=="needs_validation" for x in rows),
            "inconsistent":sum(x["audit_status"]=="inconsistent" for x in rows),
            "audited":sum(x["audit_status"]=="verified" for x in rows),
            "pending_never_attempted":sum(x["audit_status"]=="pending" and not x["last_attempt"] for x in rows),
            "pending_attempted":sum(x["audit_status"]=="pending" and bool(x["last_attempt"]) for x in rows),
            "warning_counts":{w:sum(w in x["quality_warnings"] for x in rows)
                              for w in sorted({w for x in rows for w in x["quality_warnings"]})},
            "rows":rows}

@app.get("/api/history-audit")
async def history_audit():
    """Compact actionable report; do not confuse field coverage with validation."""
    report=await history_coverage()
    rows=report.pop("rows")
    pending=[x for x in rows if x["audit_status"]=="pending"]
    return {**report,
        "pending_symbols":[{"symbol":x["symbol"],"effective_date":x["effective_date"],
            "missing":x["missing"],"error":x["error"],
            "split_day_4h_status":x["split_day_4h_status"],
            "last_attempt":x["last_attempt"]} for x in pending],
        "quality_examples":[{"symbol":x["symbol"],"warnings":x["quality_warnings"]}
            for x in rows if x["quality_warnings"]][:20],
        "note":"Completed fields are not independent price validation."}

FINNHUB_PROBE = {"status":"idle","mode":None,"started_at":None,"finished_at":None,"requested":0,"subscribed":0,"symbols_with_trades":0,"trade_messages":0,"trades":0,"errors":[],"seen_symbols":[],"last_trade_at":None,"limit_results":[],"max_without_limit_error":None}
_FINNHUB_PROBE_TASK = None

def _finnhub_token():
    return os.environ.get("FINNHUB_API_KEY") or os.environ.get("FINNHUB_TOKEN")

async def _finnhub_limit_trial(token, syms, count, settle=2.0):
    errors=[];seen=set();trade_messages=trades=0
    async with websockets.connect("wss://ws.finnhub.io?token="+token,open_timeout=15,ping_interval=20,ping_timeout=20,max_size=2_000_000) as ws:
        for sym in syms[:count]:
            await ws.send(json.dumps({"type":"subscribe","symbol":sym}))
            await asyncio.sleep(0.015)
        deadline=time.monotonic()+settle
        while time.monotonic()<deadline:
            try: raw=await asyncio.wait_for(ws.recv(),timeout=min(.5,max(.05,deadline-time.monotonic())))
            except asyncio.TimeoutError: continue
            try: msg=json.loads(raw)
            except Exception: continue
            if msg.get("type")=="error":
                err=str(msg.get("msg") or msg)[:300]
                if err not in errors:errors.append(err)
            elif msg.get("type")=="trade":
                trade_messages+=1;data=msg.get("data") or [];trades+=len(data)
                seen.update(str(x.get("s") or "").upper() for x in data if x.get("s"))
    too_many=any("too many symbols" in e.lower() for e in errors)
    return {"count":count,"accepted":not too_many,"too_many_symbols":too_many,"errors":errors,"symbols_with_trades":len(seen),"trade_messages":trade_messages,"trades":trades}

FINNHUB_LIVE={"status":"idle","connected":False,"selected":[],"ready_slots":[],"hot_slots":[],"reserve_slots":2,"updates":0,"last_update":None,"error":None}

def _live_rise_pct(sym):
    q=QUOTES.get(sym) or {}
    try:
        p=float(q.get("price"));ref=float(q.get("previous_close"));return (p/ref-1)*100 if ref>0 else None
    except (TypeError,ValueError,ZeroDivisionError):return None

def select_finnhub_live_symbols():
    # 53 proven account slots: 36 readiness + 15 movers >=30% + 2 reserve.
    ranked=[]
    for sym,a in ANALYTICS.items():
        if sym not in UNIVERSE or not a.get("active"):continue
        ranked.append((-(float(a.get("readiness_pct") or a.get("score") or 0)),int(a.get("missing_count") or 99),sym))
    ready=[x[2] for x in sorted(ranked)[:36]]
    hot=[]
    for sym in UNIVERSE:
        pct=_live_rise_pct(sym)
        if pct is not None and pct>=30 and sym not in ready:hot.append((pct,sym))
    hot=[sym for pct,sym in sorted(hot,reverse=True)[:15]]
    return ready,hot,ready+hot

async def massive_float_loop():
    """Fetch provider-reported free float from Massive in the background."""
    await asyncio.sleep(95)
    token=os.environ.get("MASSIVE_API_KEY","").strip()
    if not token:
        FUNDAMENTALS_STATUS.update(massive="disabled",massive_last_error="MASSIVE_API_KEY missing")
        return
    FUNDAMENTALS_STATUS.update(massive="running",massive_last_error=None)
    while True:
        changed=False
        try:
            async with httpx.AsyncClient(timeout=12,follow_redirects=True) as client:
                for sym in list(UNIVERSE):
                    cached=FUNDAMENTALS.get(sym) or {}
                    if cached.get("free_float_source")=="massive_float" and cached.get("free_float_checked_at"):
                        try:
                            if (utcnow()-datetime.fromisoformat(cached["free_float_checked_at"])).total_seconds()<86400:continue
                        except (TypeError,ValueError):pass
                    try:
                        r=await low_float.massive_get(client, "https://api.massive.com/stocks/vX/float", token, params={"ticker":sym})
                        if r.status_code==429:
                            FUNDAMENTALS_STATUS.update(massive="rate_limited",massive_last_error="HTTP 429",massive_last_scan=utcnow().isoformat(),massive_last_symbol=sym)
                            if changed:save_persistent_state(force=True)
                            await asyncio.sleep(75);break
                        if r.status_code in (401,402,403):
                            FUNDAMENTALS_STATUS.update(massive="access_error",massive_last_error="HTTP "+str(r.status_code),massive_last_scan=utcnow().isoformat(),massive_last_symbol=sym)
                            break
                        r.raise_for_status()
                        payload=r.json() if r.content else {}
                        results=payload.get("results") if isinstance(payload,dict) else None
                        row=(results[0] if isinstance(results,list) and results else results) or {}
                        raw=row.get("free_float")
                        if raw is None:raw=row.get("freeFloat")
                        if raw is None:raw=row.get("float")
                        if raw is None:raw=row.get("float_shares")
                        if raw is None:raw=row.get("floatShares")
                        try:float_shares=float(raw)
                        except (TypeError,ValueError):float_shares=None
                        FUNDAMENTALS[sym]={**cached,
                            "free_float":float_shares,
                            "free_float_source":"massive_float" if float_shares is not None else None,
                            "free_float_checked_at":utcnow().isoformat()}
                        FUNDAMENTALS_STATUS.update(massive="working" if float_shares is not None else "no_data",massive_last_error=None,massive_last_scan=utcnow().isoformat(),massive_last_symbol=sym,massive_http_status=r.status_code)
                        changed=True
                    except Exception as exc:
                        FUNDAMENTALS_STATUS.update(massive="error",massive_last_error=f"{type(exc).__name__}: {str(exc)[:160]}",massive_last_scan=utcnow().isoformat(),massive_last_symbol=sym)
                    # Massive Basic is deliberately paced to stay below the free-plan request ceiling.
                    await asyncio.sleep(15)
            if changed:save_persistent_state(force=True)
        except Exception as exc:
            FUNDAMENTALS_STATUS.update(massive="error",massive_last_error=f"{type(exc).__name__}: {str(exc)[:160]}",massive_last_scan=utcnow().isoformat())
        # Resume soon: completed symbols are cached for 24h, so each pass naturally continues the backlog.
        await asyncio.sleep(90)


async def finnhub_country_loop():
    """Finnhub is used here only to resolve issuer country for UI flags."""
    await asyncio.sleep(75)
    token=_finnhub_token()
    if not token:return
    while True:
        changed=False
        try:
            async with httpx.AsyncClient(timeout=10,follow_redirects=True) as client:
                for sym in list(UNIVERSE):
                    cached=FINNHUB_COUNTRIES.get(sym) or {}
                    fundamentals=FUNDAMENTALS.get(sym) or {}
                    if (cached.get("country") or cached.get("checked")) and fundamentals.get("market_cap") is not None:
                        continue
                    try:
                        r=await client.get("https://finnhub.io/api/v1/stock/profile2",params={"symbol":sym,"token":token})
                        if r.status_code==429:
                            await asyncio.sleep(65);break
                        r.raise_for_status()
                        profile=r.json() if r.content else {}
                        country=str(profile.get("country") or "").strip()
                        FINNHUB_COUNTRIES[sym]={"country":country,"checked":utcnow().isoformat(),"source":"finnhub_profile2"}
                        # Same already-authorized Profile 2 response supplies market cap.
                        # Keep it isolated from every readiness/price/borrow calculation.
                        try:market_cap_m=float(profile.get("marketCapitalization"))
                        except (TypeError,ValueError):market_cap_m=None
                        try:shares_out_m=float(profile.get("shareOutstanding"))
                        except (TypeError,ValueError):shares_out_m=None
                        FUNDAMENTALS[sym]={**(FUNDAMENTALS.get(sym) or {}),
                            "market_cap":market_cap_m*1_000_000 if market_cap_m is not None else None,
                            "shares_outstanding":shares_out_m*1_000_000 if shares_out_m is not None else None,
                            "market_cap_source":"finnhub_profile2","updated_at":utcnow().isoformat()}
                        changed=True
                    except Exception:
                        # Leave unresolved so a later pass can retry; never guess a country.
                        pass
                    await asyncio.sleep(1.1)
            if changed:save_persistent_state(force=True)
        except Exception:
            pass
        await asyncio.sleep(21600)

async def finnhub_live_loop():
    await asyncio.sleep(55)
    token=_finnhub_token()
    if not token:FINNHUB_LIVE.update(status="disabled",error="Finnhub key missing");return
    while True:
        try:
            FINNHUB_LIVE.update(status="connecting",connected=False,error=None)
            async with websockets.connect("wss://ws.finnhub.io?token="+token,open_timeout=15,ping_interval=20,ping_timeout=20,max_size=2_000_000) as ws:
                active=set();FINNHUB_LIVE.update(status="running",connected=True)
                while True:
                    ready,hot,wanted=select_finnhub_live_symbols();wanted=set(wanted)
                    for sym in sorted(active-wanted):await ws.send(json.dumps({"type":"unsubscribe","symbol":sym}));active.discard(sym)
                    for sym in sorted(wanted-active):await ws.send(json.dumps({"type":"subscribe","symbol":sym}));active.add(sym);await asyncio.sleep(.015)
                    FINNHUB_LIVE["selected"]=sorted(active);FINNHUB_LIVE["ready_slots"]=ready;FINNHUB_LIVE["hot_slots"]=hot
                    try:raw=await asyncio.wait_for(ws.recv(),timeout=2)
                    except asyncio.TimeoutError:continue
                    try:msg=json.loads(raw)
                    except Exception:continue
                    if msg.get("type")=="error":FINNHUB_LIVE["error"]=str(msg.get("msg") or msg)[:300];continue
                    if msg.get("type")!="trade":continue
                    for trade in msg.get("data") or []:
                        sym=str(trade.get("s") or "").upper()
                        if sym not in active or sym not in UNIVERSE:continue
                        try:p=float(trade.get("p"));ts=int(trade.get("t") or 0)
                        except (TypeError,ValueError):continue
                        if p<=0:continue
                        q=QUOTES.get(sym) or {};old_ts=q.get("market_timestamp")
                        market_ts=datetime.fromtimestamp(ts/1000,tz=timezone.utc).isoformat() if ts else utcnow().isoformat()
                        # Preserve Yahoo session fields used by analytics; Finnhub supplies the tick price/time.
                        QUOTES[sym]={**q,"symbol":sym,"price":p,"market_timestamp":market_ts,"received_at":utcnow().isoformat(),"source":"finnhub_live","previous_source":q.get("source")}
                        FINNHUB_LIVE["updates"]+=1;FINNHUB_LIVE["last_update"]=utcnow().isoformat()
        except Exception as exc:
            FINNHUB_LIVE.update(status="reconnecting",connected=False,error=type(exc).__name__+": "+str(exc)[:250]);await asyncio.sleep(10)

FINNHUB_TICKER_PROBE={"status":"idle","started_at":None,"finished_at":None,"symbol":"FFAI","messages":0,"trade_messages":0,"trades":0,"last_price":None,"last_trade_at":None,"message_types":[],"raw_samples":[],"errors":[]}
_FINNHUB_TICKER_TASK=None

async def run_finnhub_ticker_probe(seconds=30):
    global FINNHUB_TICKER_PROBE
    token=_finnhub_token();seconds=max(10,min(int(seconds),90))
    report={"status":"running","started_at":utcnow().isoformat(),"finished_at":None,"symbol":"FFAI","seconds":seconds,"messages":0,"trade_messages":0,"trades":0,"last_price":None,"last_trade_at":None,"message_types":[],"raw_samples":[],"errors":[]}
    FINNHUB_TICKER_PROBE=report
    if not token:report.update(status="error",finished_at=utcnow().isoformat(),errors=["Finnhub key missing"]);return
    # Finnhub permits one WebSocket per key. Temporarily close the production
    # live socket so this isolated FFAI diagnostic can own that connection.
    FINNHUB_LIVE["probe_pause"]=True
    deadline=time.monotonic()+seconds
    try:
        await asyncio.sleep(3)
        async with websockets.connect("wss://ws.finnhub.io?token="+token,open_timeout=15,ping_interval=20,ping_timeout=20,max_size=2_000_000) as ws:
            await ws.send(json.dumps({"type":"subscribe","symbol":"FFAI"}))
            while time.monotonic()<deadline:
                try:raw=await asyncio.wait_for(ws.recv(),timeout=min(2,max(.1,deadline-time.monotonic())))
                except asyncio.TimeoutError:continue
                report["messages"]+=1
                if len(report["raw_samples"])<8:report["raw_samples"].append(str(raw)[:1000])
                try:msg=json.loads(raw)
                except Exception:continue
                typ=str(msg.get("type") or "unknown");
                if typ not in report["message_types"]:report["message_types"].append(typ)
                if typ=="error":
                    err=str(msg.get("msg") or msg)[:300]
                    if err not in report["errors"]:report["errors"].append(err)
                elif typ=="trade":
                    data=msg.get("data") or [];report["trade_messages"]+=1;report["trades"]+=len(data)
                    for t in data:
                        if str(t.get("s") or "").upper()=="FFAI":
                            report["last_price"]=t.get("p");report["last_trade_at"]=t.get("t")
        report["status"]="complete"
    except Exception as exc:
        report["status"]="error";report["errors"].append(type(exc).__name__+": "+str(exc)[:300])
    finally:
        report["finished_at"]=utcnow().isoformat();FINNHUB_LIVE["probe_pause"]=False

async def run_finnhub_limit_probe():
    global FINNHUB_PROBE
    token=_finnhub_token();syms=sorted(UNIVERSE);started=utcnow().isoformat()
    report={"status":"running","mode":"limit_single_socket","started_at":started,"finished_at":None,"requested":len(syms),"subscribed":0,"symbols_with_trades":0,"trade_messages":0,"trades":0,"errors":[],"seen_symbols":[],"last_trade_at":None,"limit_results":[],"max_without_limit_error":None,"first_rejected_at":None}
    FINNHUB_PROBE=report
    if not token:
        report["status"]="error";report["errors"]=["Missing FINNHUB_API_KEY (or FINNHUB_TOKEN) environment variable"];report["finished_at"]=utcnow().isoformat();return
    seen=set();accepted=0
    try:
        # Deliberately keep ONE WebSocket open for the whole test. This avoids
        # confusing Finnhub's connection/rate limit (HTTP 429) with its symbol cap.
        async with websockets.connect("wss://ws.finnhub.io?token="+token,open_timeout=15,ping_interval=20,ping_timeout=20,max_size=2_000_000) as ws:
            for idx,sym in enumerate(syms,1):
                await ws.send(json.dumps({"type":"subscribe","symbol":sym}))
                report["subscribed"]=idx
                rejected=False;other_errors=[]
                # Give the server a short chance to reject this exact addition.
                deadline=time.monotonic()+0.12
                while time.monotonic()<deadline:
                    try:raw=await asyncio.wait_for(ws.recv(),timeout=max(.01,deadline-time.monotonic()))
                    except asyncio.TimeoutError:break
                    try:msg=json.loads(raw)
                    except Exception:continue
                    if msg.get("type")=="error":
                        err=str(msg.get("msg") or msg)[:300]
                        if "too many symbols" in err.lower():rejected=True
                        elif err not in other_errors:other_errors.append(err)
                    elif msg.get("type")=="trade":
                        report["trade_messages"]+=1;data=msg.get("data") or [];report["trades"]+=len(data)
                        seen.update(str(x.get("s") or "").upper() for x in data if x.get("s"));report["last_trade_at"]=utcnow().isoformat()
                if other_errors:
                    for err in other_errors:
                        if err not in report["errors"]:report["errors"].append(err)
                if rejected:
                    report["first_rejected_at"]=idx;report["limit_results"].append({"count":idx,"symbol":sym,"accepted":False,"too_many_symbols":True});break
                accepted=idx
                if idx in (10,20,30,40,50,75,100,150,200,len(syms)):
                    report["limit_results"].append({"count":idx,"symbol":sym,"accepted":True,"too_many_symbols":False})
                report["max_without_limit_error"]=accepted;report["symbols_with_trades"]=len(seen);report["seen_symbols"]=sorted(seen)
                await asyncio.sleep(.02)
            # Drain briefly so a delayed rejection is not missed.
            drain_deadline=time.monotonic()+2
            while time.monotonic()<drain_deadline and report["first_rejected_at"] is None:
                try:raw=await asyncio.wait_for(ws.recv(),timeout=.25)
                except asyncio.TimeoutError:continue
                try:msg=json.loads(raw)
                except Exception:continue
                if msg.get("type")=="error" and "too many symbols" in str(msg.get("msg") or msg).lower():
                    report["first_rejected_at"]=report["subscribed"];report["max_without_limit_error"]=max(0,report["subscribed"]-1);report["limit_results"].append({"count":report["subscribed"],"accepted":False,"too_many_symbols":True,"delayed":True});break
                if msg.get("type")=="trade":
                    report["trade_messages"]+=1;data=msg.get("data") or [];report["trades"]+=len(data);seen.update(str(x.get("s") or "").upper() for x in data if x.get("s"))
    except Exception as exc:
        report["errors"].append(type(exc).__name__+": "+str(exc)[:300])
    report["symbols_with_trades"]=len(seen);report["seen_symbols"]=sorted(seen);report["finished_at"]=utcnow().isoformat();report["status"]="complete" if not report["errors"] else "complete_with_errors"

async def run_finnhub_probe(seconds=120):
    global FINNHUB_PROBE
    token=_finnhub_token();syms=sorted(UNIVERSE)
    report={"status":"running","mode":"coverage","started_at":utcnow().isoformat(),"finished_at":None,"requested":len(syms),"subscribed":0,"symbols_with_trades":0,"trade_messages":0,"trades":0,"errors":[],"seen_symbols":[],"last_trade_at":None,"limit_results":[],"max_without_limit_error":None};FINNHUB_PROBE=report
    if not token:
        report["status"]="error";report["errors"]=["Missing FINNHUB_API_KEY (or FINNHUB_TOKEN) environment variable"];report["finished_at"]=utcnow().isoformat();return
    seen=set()
    try:
        async with websockets.connect("wss://ws.finnhub.io?token="+token,open_timeout=15,ping_interval=20,ping_timeout=20,max_size=2_000_000) as ws:
            for sym in syms:
                await ws.send(json.dumps({"type":"subscribe","symbol":sym}));report["subscribed"]+=1;await asyncio.sleep(.01)
            deadline=time.monotonic()+max(30,min(int(seconds),600))
            while time.monotonic()<deadline:
                try:raw=await asyncio.wait_for(ws.recv(),timeout=min(10,max(.1,deadline-time.monotonic())))
                except asyncio.TimeoutError:continue
                try:msg=json.loads(raw)
                except Exception:continue
                if msg.get("type")=="trade":
                    report["trade_messages"]+=1;data=msg.get("data") or [];report["trades"]+=len(data)
                    for trade in data:
                        sym=str(trade.get("s") or "").upper()
                        if sym in UNIVERSE:seen.add(sym)
                    report["last_trade_at"]=utcnow().isoformat()
                elif msg.get("type")=="error":
                    err=str(msg.get("msg") or msg)[:300]
                    if err not in report["errors"]:report["errors"].append(err)
                report["symbols_with_trades"]=len(seen);report["seen_symbols"]=sorted(seen)
    except Exception as exc:report["errors"].append(type(exc).__name__+": "+str(exc)[:300])
    report["symbols_with_trades"]=len(seen);report["seen_symbols"]=sorted(seen);report["finished_at"]=utcnow().isoformat();report["status"]="complete" if not report["errors"] else "complete_with_errors"

@app.post("/api/finnhub-probe/start")
async def start_finnhub_probe(seconds: int=120):
    global _FINNHUB_PROBE_TASK
    if _FINNHUB_PROBE_TASK and not _FINNHUB_PROBE_TASK.done():return {"started":False,"reason":"probe already running","report":FINNHUB_PROBE}
    _FINNHUB_PROBE_TASK=asyncio.create_task(run_finnhub_probe(seconds));return {"started":True,"mode":"coverage","seconds":max(30,min(int(seconds),600)),"universe":len(UNIVERSE)}

@app.post("/api/finnhub-probe/ffai")
async def start_finnhub_ffai_probe(seconds: int=30):
    global _FINNHUB_TICKER_TASK
    if _FINNHUB_TICKER_TASK and not _FINNHUB_TICKER_TASK.done():return {"started":False,"reason":"FFAI probe already running","report":FINNHUB_TICKER_PROBE}
    _FINNHUB_TICKER_TASK=asyncio.create_task(run_finnhub_ticker_probe(seconds));return {"started":True,"symbol":"FFAI","seconds":max(10,min(int(seconds),90))}

@app.get("/api/finnhub-probe/ffai")
async def finnhub_ffai_probe_status():
    return {**FINNHUB_TICKER_PROBE,"key_configured":bool(_finnhub_token())}

@app.post("/api/finnhub-probe/limit")
async def start_finnhub_limit_probe():
    global _FINNHUB_PROBE_TASK
    if _FINNHUB_PROBE_TASK and not _FINNHUB_PROBE_TASK.done():return {"started":False,"reason":"probe already running","report":FINNHUB_PROBE}
    _FINNHUB_PROBE_TASK=asyncio.create_task(run_finnhub_limit_probe());return {"started":True,"mode":"limit","universe":len(UNIVERSE),"note":"Tests progressively, then binary-searches the exact symbol boundary."}

@app.get("/api/finnhub-probe")
async def finnhub_probe_status():
    return {**FINNHUB_PROBE,"universe_now":len(UNIVERSE),"key_configured":bool(_finnhub_token()),"note":"Limit mode measures subscription rejection; trade activity is not required to identify the cap."}

@app.get("/api/finnhub-live")
async def finnhub_live_status():
    return {**FINNHUB_LIVE,"selected_count":len(FINNHUB_LIVE.get("selected") or []),"ready_count":len(FINNHUB_LIVE.get("ready_slots") or []),"hot_count":len(FINNHUB_LIVE.get("hot_slots") or []),"capacity":53,"allocation":{"ready":36,"hot_30pct":15,"reserve":2}}

@app.get("/api/diagnostics/{symbol}")
async def ticker_diagnostics(symbol: str):
    symbol=re.sub(r"[^A-Z0-9.-]","",symbol.upper())[:12]
    # Never serve a restored pre-v4 readiness score after a deployment.
    # Diagnostics must remain available even if a background calculation fails.
    return {"symbol":symbol,"in_split_universe":symbol in UNIVERSE,"server_time":utcnow().isoformat(),"last_market_scan":STATE["last_market_scan"],"last_borrow_scan":STATE["last_borrow_scan"],
            "split":UNIVERSE.get(symbol),"history":HISTORY.get(symbol),
            "quote":QUOTES.get(symbol),"borrow":BORROW.get(symbol),
            "signal":ANALYTICS.get(symbol),
            "note":"A rally alone does not establish a qualifying reverse split."}


@app.get("/opportunities", response_class=HTMLResponse)
async def opportunities_page():
    return HTMLResponse((Path(__file__).parent / "opportunities.html").read_text("utf-8"))

@app.get("/api/opportunities")
async def opportunities_data():
    return opportunities.payload()


# Focus is isolated from readiness and makes no requests in the HTTP path.
def _focus_queue(symbols):
    for symbol in symbols:
        if len(_AI_RISK_PRIORITY)>=50:break
        _AI_RISK_PRIORITY.setdefault(symbol,time.time())
    if symbols:_AI_RISK_WAKE.set()


def _focus_rows():
    rows=[]
    for sym,a in list(ANALYTICS.items()):
        if not a.get('active'):continue
        q=QUOTES.get(sym) or {};b=BORROW.get(sym) or {};h=HISTORY.get(sym) or {}
        retest=support_retest_signal(sym,HISTORY)
        chart=SUPPORT_PATTERN_CACHE.get(sym) or {}
        study_bars=focus.pattern_bars(chart.get('candles') or [],h.get('effective_date'),utcnow(),120) if focus.fresh(chart.get('updated_at'),utcnow(),21600) else []
        rows.append({'symbol':sym,'source':'أسهم التقسيم','href':'/dashboard?focus='+sym,
                     'market':'split','already_rallied':bool(a.get('top_10_verified')),'study_bars':study_bars,
                     'price':q.get('price'),'price_at':q.get('received_at'),
                     'available':b.get('available'),'borrow_at':b.get('received_at'),
                     'rsi':a.get('rsi_daily'),'support':a.get('effective_low'),
                     'sessions':a.get('effective_sessions'),'broken':a.get('new_low_today'),
                     'verified':bool(h.get('verified') and focus.fresh(h.get('updated_at'),utcnow(),172800)),
                     'retest':retest.get('support_retest_status')=='success',
                     'retest_day':retest.get('support_retest_time'),
                     'confirmation_at':retest.get('support_retest_updated_at'),
                     'pattern_bars':study_bars[-12:]})
    for sym,row in low_float.snapshot(UNIVERSE)['rows'].items():
        f=row.get('formation') or {};q=row.get('price') or {};b=row.get('borrow') or {}
        rows.append({'symbol':sym,'source':'الفري فلوت المنخفض','href':'/low-float?focus='+sym,
                     'market':'low_float','study_bars':f.get('study_bars') or [],
                     'price':q.get('price'),'price_at':q.get('received_at'),
                     'available':b.get('available'),'borrow_at':b.get('received_at'),
                     'rsi':row.get('rsi_daily'),'support':f.get('support'),
                     'sessions':f.get('stability_sessions'),'broken':f.get('state')=='broken',
                     'verified':bool(f.get('ready')),'higher_low':f.get('higher_low'),
                     'up_down_volume_ratio':f.get('up_down_volume_ratio'),
                     'retest':f.get('retest_state')=='success','retest_day':f.get('retest_date'),'confirmation_at':f.get('checked_at'),
                     'pattern_bars':[bar for bar in (f.get('pattern_bars') or []) if bar.get('date','')<utcnow().astimezone(ZoneInfo('America/New_York')).date().isoformat()]})
    # Research includes otherwise eligible cached low-float stocks whose price
    # moved above $5; current price filtering must not erase historical winners.
    visible={r['symbol'] for r in rows}
    for sym,row in list(low_float.ROWS.items()):
        analysis=row.get('daily_analysis') or {}
        if sym not in visible and low_float.eligible(row,UNIVERSE) and focus.fresh(analysis.get('checked_at'),utcnow(),172800):
            rows.append({'symbol':sym,'market':'low_float','study_only':True,'verified':bool(analysis.get('ready')),
                         'study_bars':analysis.get('study_bars') or []})
    return rows


@app.get('/api/focus')
async def focus_snapshot(market: str='split'):
    if market not in {'split','low_float'}:
        return Response('Unknown focus market',status_code=400)
    snapshot=focus.SNAPSHOT.get('pools',{}).get(market) or {'picks':[],'watching':[],'remembered':[],'events':[],'market':market,'status':'starting'}
    snapshot={k:v for k,v in snapshot.items() if k!='pools'}
    if snapshot.get('generated_at') and not focus.fresh(snapshot['generated_at'],utcnow(),60):
        return {**snapshot,'picks':[],'status':'stale','note':'حساب القائمة قديم؛ الترشيحات معلقة حتى تحديث البيانات.'}
    return snapshot


@app.get('/focus')
async def focus_page():
    return HTMLResponse((Path(__file__).parent/'focus.html').read_text('utf-8'))


def _quiet_rsi(symbol):
    live=LIVE_RSI.get(symbol) or {};hist=HISTORY.get(symbol) or {}
    return wilder_rsi_live_from_history(symbol), live.get('updated_at') or hist.get('rsi_live_updated_at') or hist.get('updated_at')

@app.get('/api/quiet-hunt')
async def quiet_hunt_snapshot():
    snapshot=quiet_hunt.SNAPSHOT
    if snapshot.get('generated_at') and not hunt.recent(snapshot['generated_at'],utcnow(),90):
        return {**snapshot,'status':'stale','rows':[]}
    return snapshot

@app.get('/quiet-hunt')
async def quiet_hunt_page():
    return HTMLResponse((Path(__file__).parent/'quiet-hunt.html').read_text('utf-8'))

@app.get('/api/hunt')
async def hunt_snapshot():
    snapshot=hunt.SNAPSHOT
    if snapshot.get('generated_at') and not hunt.recent(snapshot['generated_at'],utcnow(),90):
        return {**snapshot,'status':'stale','rows':[]}
    return snapshot

@app.get('/hunt')
async def hunt_page():
    return HTMLResponse((Path(__file__).parent/'hunt.html').read_text('utf-8'))


def _pulse_split_dates():
    # First post-split TRADING dates, not legal effectiveness on a weekend.
    dates={s:m['effective_date'] for s,m in list(UNIVERSE.items()) if m.get('effective_date')}
    for s,m in CONFIRMED_SPLITS.items():
        dates[s]=max(dates.get(s,''),m['effective_date'])
    return dates


def _pulse_groups():
    groups={s:'أسهم التقسيم' for s in UNIVERSE}
    groups.update({s:'قليلة الفلوت' for s,r in list(low_float.ROWS.items()) if low_float.eligible(r,UNIVERSE)})
    return groups

@app.get('/api/market-pulse')
async def pulse_data():
    # Cache-only HTTP path; no upstream requests or expensive calculations.
    data=market_pulse.SNAPSHOT
    try: age=time.time()-datetime.fromisoformat(data['generated_at']).timestamp()
    except (KeyError,ValueError,TypeError): age=9999
    return {**data,'status':'stale','label':'التحديث متأخر؛ التقييم معلّق'} if age>90 and data.get('generated_at') else data

@app.get('/assets/market-pulse.js')
async def pulse_script():
    return Response((Path(__file__).parent/'market_pulse.js').read_text('utf-8'), media_type='application/javascript')


# A separate read-only projection for change tracking. No upstream HTTP calls.
def _watch_rows():
    result={}
    analytics_fresh=data_freshness({'at':STATE.get('last_analytics')},'at',90)['status']=='fresh'
    for sym,meta in list(UNIVERSE.items()):
        b=BORROW.get(sym) or {};h=HISTORY.get(sym) or {};a=ANALYTICS.get(sym) or {};q=QUOTES.get(sym) or {}
        values={}
        borrow_fresh=data_freshness(b,'received_at',1200)['status']=='fresh'
        quote_fresh=data_freshness(q,'received_at',900)['status']=='fresh'
        history_fresh=h.get('verified') and data_freshness(h,'updated_at',172800)['status']=='fresh'
        if borrow_fresh:values['available']=b.get('available')
        if history_fresh and analytics_fresh and quote_fresh:
            values.update(stability=a.get('stability_sessions'),broken=a.get('new_low_today'),support=a.get('effective_low'))
            r=support_retest_signal(sym,HISTORY)
            if data_freshness(r,'support_retest_updated_at',21600)['status']=='fresh':values['retest']=r.get('support_retest_status')
            # Mirror the ready-list candidate gate (including the recent-run quarantine).
            if borrow_fresh:
                av=b.get('available');rs=a.get('rsi_daily');dist=a.get('effective_distance_pct');st=a.get('stability_sessions')
                if all(type(v) in {int,float} and math.isfinite(v) for v in (av,rs,dist,st)) and type(a.get('half_reached')) is bool:
                    surge=bool((h.get('top_10_verified') and (h.get('top_10_gain_pct') or 0)>=70 and (h.get('top_10_sessions_since_peak') if h.get('top_10_sessions_since_peak') is not None else 99)<10)
                              or (h.get('surge70_verified') and (h.get('surge70_gain_pct') or 0)>=70 and (h.get('surge70_sessions_since_peak') if h.get('surge70_sessions_since_peak') is not None else 99)<10))
                    values['ready']=bool(not surge and av<15000 and rs<=35 and a['half_reached'] and st>=2 and 0<=dist<=30)
        result[sym]={'context':meta.get('effective_date'),'market':'split','values':values}
    for sym,row in list(low_float.ROWS.items()):
        if not low_float.eligible(row,UNIVERSE):continue
        values={};b=row.get('borrow') or {}
        if data_freshness(b,'received_at',1200)['status']=='fresh':values['available']=b.get('available')
        f=low_float.formation(row)
        if f.get('ready') and data_freshness(row.get('price') or {},'received_at',900)['status']=='fresh':
            values.update(stability=f.get('stability_sessions'),support=f.get('support'),broken=f.get('state')=='broken')
            r='failed' if f.get('retest_state')=='broken' else f.get('retest_state')
            if r in {'success','failed','waiting'}:values['retest']=r
        result[sym]={'context':'low_float','market':'low_float','values':values}
    return result

@app.get('/api/changes')
async def watch_changes(after: int | None=None, limit: int=250, symbols: str='', journal: str=''):
    if after is not None and after<0:return Response('Invalid cursor',status_code=400)
    requested=[s for s in symbols.upper().split(',') if re.fullmatch(r'[A-Z0-9.-]{1,12}',s)][:150]
    return await asyncio.to_thread(watch_journal.JOURNAL.page,after,limit,requested,journal[:64])

@app.get('/assets/watch-plans.js')
async def watch_plans_script():
    return Response((Path(__file__).parent/'watch-plans.js').read_text('utf-8'),media_type='application/javascript')

@app.get('/assets/watch-plans.css')
async def watch_plans_style():
    return Response((Path(__file__).parent/'watch-plans.css').read_text('utf-8'),media_type='text/css')

def _rebound_candidates():
    # Read-only snapshot from the existing engines, with no changes to their feeds.
    out = {}
    for sym, q in list(QUOTES.items()):
        out[sym] = {**q, "available": (BORROW.get(sym) or {}).get("available"),
                    "free_float": (FUNDAMENTALS.get(sym) or {}).get("free_float")}
    for sym, row in list(low_float.ROWS.items()):
        q = row.get("price") or row.get("quote") or {}
        if isinstance(q, dict):
            out.setdefault(sym, {**q, "free_float": row.get("free_float"),
                                "available": (row.get("borrow") or {}).get("available")})
    return out

@app.get('/api/rebound-hunt')
async def rebound_data():
    return rebound_hunt.view()

@app.get('/assets/rebound-hunt.js')
async def rebound_script():
    return Response((Path(__file__).parent/'rebound-hunt.js').read_text('utf-8'), media_type='application/javascript')
