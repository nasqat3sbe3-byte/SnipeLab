"""Prospective ledger: observed completed candles, not trade fills."""
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
NY=ZoneInfo("America/New_York")
GOALS=(10,20,30,50)
def iso(t): return t.astimezone(timezone.utc).isoformat()
def dt(s): return datetime.fromisoformat(s)
def base(p,t): return {"price":p,"at":iso(t),"high":p,"low":p,"bars":0,"hits":{}}
def update(b,c):
    if c["t"]<dt(b["at"]): return
    b["bars"]+=1
    b["high"]=max(b["high"],c["h"])
    b["low"]=min(b["low"],c["l"])
    for g in GOALS:
        if c["h"]+1e-9>=b["price"]*(1+g/100):
            b["hits"].setdefault(str(g),iso(c["t"]+timedelta(minutes=5)))
class Ledger:
    def __init__(self,records=None): self.records=records or {}
    def prune(self,now):
        cutoff=(now.astimezone(NY).date()-timedelta(days=35)).isoformat()
        self.records={k:r for k,r in self.records.items() if r["date"]>=cutoff}
    def enroll(self,row,now):
        local=now.astimezone(NY)
        m=local.hour*60+local.minute
        if local.weekday()>=5 or row.get("state")=="failed": return
        if 240<=m<570: phase,start,end="pre",240,570
        elif 960<=m<1200: phase,start,end="after",960,1200
        else: return
        midnight=local.replace(hour=0,minute=0,second=0,microsecond=0)
        last=dt(row["last_bar"])
        if not midnight+timedelta(minutes=start)<=last<midnight+timedelta(minutes=end) or not 300<=(now-last).total_seconds()<=1200: return
        day=local.date().isoformat()
        key=day+":"+phase+":"+row["symbol"]
        p=row["price"]
        if not p or p<=0: return
        if key not in self.records:
            z=row.get("active_zone") or {}
            self.records[key]={"symbol":row["symbol"],"date":day,"phase":phase,"entry":base(p,now),"price_at":iso(last+timedelta(minutes=5)),"end":iso(midnight+timedelta(minutes=end)),"state":row.get("state"),"support":row.get("support"),"lo":z.get("low"),"hi":z.get("high"),"stop":row.get("stop"),"target":row.get("target"),"available":row.get("available"),"free_float":row.get("free_float"),"after_gain":row.get("after_gain"),"resistances":row.get("resistances",[])[:3],"support_test":None,"rebound":None,"last_bar":None,"last_fetch":None,"stop_at":None,"ambiguous":[],"before_stop":{},"failed_at":None,"finalized":False}
        r=self.records[key]
        if row.get("state") in ("rebound","ready") and r["rebound"] is None: r["rebound"]=base(p,now)
    def ingest(self,symbol,bars,now,row=None):
        for r in self.records.values():
            if r["symbol"]!=symbol or r["finalized"] or now>dt(r["end"])+timedelta(minutes=30): continue
            for c in bars:
                t=c["t"]
                if t<dt(r["entry"]["at"]) or t+timedelta(minutes=5)>dt(r["end"]) or t+timedelta(minutes=5)>now: continue
                if r["last_bar"] and t<=dt(r["last_bar"]): continue
                r["last_bar"]=iso(t)
                close=iso(t+timedelta(minutes=5))
                before=set(r["entry"]["hits"])
                update(r["entry"],c)
                new=set(r["entry"]["hits"])-before
                if not r["stop_at"] and r["stop"] is not None:
                    if c["l"]<=r["stop"]:
                        r["stop_at"]=close
                        r["ambiguous"]=sorted(new,key=int)
                    else:
                        for g in new: r["before_stop"][g]=close
                if r["support_test"]:
                    update(r["support_test"],c)
                elif r["lo"] is not None and r["hi"] is not None and c["l"]<=r["hi"]*1.01 and c["h"]>=r["lo"]*.99:
                    r["support_test"]=base(c["c"],t+timedelta(minutes=5))
                if r["rebound"]: update(r["rebound"],c)
            r["last_fetch"]=iso(now)
            if row and row.get("state")=="failed" and not r["failed_at"]: r["failed_at"]=iso(now)
            if now>=dt(r["end"])+timedelta(minutes=5): r["finalized"]=True
    def due(self,now,attempts):
        rows=[r for r in self.records.values() if not r["finalized"] and now<=dt(r["end"])+timedelta(minutes=30) and (not r["last_fetch"] or (now-dt(r["last_fetch"])).total_seconds()>150) and now.timestamp()-attempts.get(r["symbol"],0)>90]
        rows.sort(key=lambda r:r["last_fetch"] or "")
        return rows[0]["symbol"] if rows else None
    def public(self,now):
        return sorted(({**r,"status":"closed" if r["finalized"] else "incomplete" if now>dt(r["end"])+timedelta(minutes=30) else "tracking"} for r in self.records.values()),key=lambda r:r["entry"]["at"],reverse=True)
