import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from rebound_hunt import analyze, snapshot_candidates, aggregate, support_zones, broken_zones, select_zone, retain_candidate, merge_result, session_current, pre_stage, current_alerts, resistance_zones, resistance_targets, daily_bars

NY=ZoneInfo("America/New_York")
def chart(rows, splits=None):
    return {"timestamp":[int(t.timestamp()) for t,*_ in rows],
            "indicators":{"quote":[{k:[r[i+1] for r in rows] for i,k in enumerate(("open","high","low","close"))}]},
            "events":{"splits":splits or {}}}

class ReboundTests(unittest.TestCase):
    def setUp(self):
        d=datetime(2026,12,14,15,55,tzinfo=NY)
        p=datetime(2026,12,15,4,0,tzinfo=NY)
        self.rows=[(d,2,2,2,2),(d+timedelta(minutes=5),2,2.4,2,2.35),
                   (d+timedelta(minutes=10),2.35,4,2.35,3.8),
                   (p,3.2,3.3,2.1,2.12),(p+timedelta(minutes=5),2.06,2.1,2.0,2.04),
                   (p+timedelta(minutes=10),2.04,2.08,2.0,2.06)]
        self.now=p+timedelta(minutes=16)
    def test_verified_after_and_retest(self):
        r=analyze("TEST",chart(self.rows),self.now)
        self.assertEqual(r["after_gain"],100)
        self.assertEqual(r["state"],"ready")
        self.assertEqual(r["support"],2)
    def test_launch_exact_candle_and_midpoint(self):
        r=analyze("TEST",chart(self.rows),self.now)
        a=r["launch_candle"]
        self.assertEqual(a["at"],self.rows[1][0].isoformat())
        self.assertTrue(a["confirmed_rule"])
        self.assertEqual((a["open"],a["high"],a["low"],a["close"]),(2,2.4,2,2.35))
        self.assertAlmostEqual(a["midpoint"],2.2)
        self.assertAlmostEqual(a["body_pct"],17.5)
        self.assertAlmostEqual(r["launch_low_distance_pct"],3)
        self.assertAlmostEqual(r["launch_midpoint_distance_pct"],-6.36)
    def test_launch_fallback_is_explicit(self):
        rows=self.rows[:1]+[(self.rows[1][0],2,4,2,2.05)]+self.rows[3:]
        r=analyze("TEST",chart(rows),self.now)
        self.assertIsNotNone(r)
        self.assertFalse(r["launch_candle"]["confirmed_rule"])
        self.assertEqual(r["launch_candle"]["high"],4)
    def test_no_incomplete_candle_confirmation(self):
        r=analyze("TEST",chart(self.rows),self.now-timedelta(minutes=5))
        self.assertNotEqual(r["state"],"ready")
    def test_split_rejected(self):
        split={"x":{"date":int(self.rows[3][0].timestamp())}}
        self.assertIsNone(analyze("TEST",chart(self.rows,split),self.now))
    def test_snapshot_only_prefilter(self):
        t=self.rows[0][0]+timedelta(minutes=15)
        stamp=int(t.timestamp()*1000)
        p={"tickers":[{"ticker":"TEST","day":{"h":4,"c":2},"min":{"h":3,"t":stamp}},
                      {"ticker":"REG","day":{"h":8,"c":2},"min":{"h":8,"t":int((t-timedelta(hours=2)).timestamp()*1000)}},
                      {"ticker":"PRE","day":{"c":2},"min":{"h":8,"t":int((t-timedelta(hours=10)).timestamp()*1000)}}]}
        self.assertEqual(snapshot_candidates(p,t+timedelta(minutes=1)),{"TEST":50.0})
        self.assertEqual(snapshot_candidates(p,t+timedelta(days=1)),{})
    def test_real_ohlc_aggregation_and_incomplete_bucket(self):
        t=datetime(2026,12,14,16,0,tzinfo=NY)
        bars=[{"t":t+timedelta(minutes=5*i),"o":2+i*.1,"h":3+i*.1,"l":1.9-i*.1,"c":2.1+i*.1} for i in range(3)]
        self.assertEqual(aggregate(bars,15,t+timedelta(minutes=14)),[])
        r=aggregate(bars,15,t+timedelta(minutes=15))[0]
        self.assertAlmostEqual(r["l"],1.7)
        self.assertAlmostEqual(r["h"],3.2)
        self.assertEqual(r["low_at"],bars[-1]["t"])
        self.assertEqual(r["coverage"],1)
    def test_same_low_not_multiple_touches_and_zone_bound(self):
        t=datetime(2026,12,14,16,0,tzinfo=NY)
        raw=[(2.4,2.6,2.3,2.5),(2.5,2.6,2,2.5),(2.5,2.7,2.4,2.6),
             (2.6,2.8,2.5,2.7),(2.7,2.8,2.1,2.7),(2.7,3,2.6,2.8),(2.8,3.1,2.7,3)]
        bars=[dict(t=t+timedelta(minutes=5*i),o=o,h=h,l=l,c=c) for i,(o,h,l,c) in enumerate(raw)]
        zones=support_zones(bars,1,3.1,t+timedelta(hours=1))
        self.assertTrue(all(z["high"]<=z["low"]*1.02 for z in zones))
        self.assertEqual(next(z for z in zones if z["low"]==2)["touches"],1)
    def test_multi_frame_output(self):
        r=analyze("TEST",chart(self.rows),self.now)
        self.assertEqual(set(r["candles"]),{"5","15","60"})
        self.assertEqual(r["active_zone"]["low"],2)
        self.assertEqual(r["support_version"],3)
    def test_wick_and_single_close_do_not_break(self):
        t=self.rows[3][0]
        zones=[{"low":2,"formed_at":self.rows[1][0].isoformat()}]
        pre=[dict(t=t,l=1.8,c=2.05),dict(t=t+timedelta(minutes=5),l=1.8,c=1.9)]
        broken_zones(zones,[],pre,self.rows[2][0])
        self.assertFalse(zones[0]["broken"])
        pre.append(dict(t=t+timedelta(minutes=10),l=1.8,c=2.02))
        broken_zones(zones,[],pre,self.rows[2][0])
        self.assertFalse(zones[0]["broken"])
    def test_two_closes_switch_to_lower_then_exclude(self):
        t=self.rows[3][0]
        zones=[{"low":2,"formed_at":self.rows[1][0].isoformat()},
               {"low":1.5,"formed_at":self.rows[1][0].isoformat()}]
        pre=[dict(t=t,c=1.9),dict(t=t+timedelta(minutes=5),c=1.89)]
        broken_zones(zones,[],pre,self.rows[2][0])
        self.assertEqual(select_zone(zones)["low"],1.5)
        pre += [dict(t=t+timedelta(minutes=10),c=1.4),dict(t=t+timedelta(minutes=15),c=1.39)]
        broken_zones(zones,[],pre,self.rows[2][0])
        self.assertIsNone(select_zone(zones))
    def test_gap_is_not_confirmed_break(self):
        t=self.rows[3][0]
        zones=[{"low":2,"formed_at":self.rows[1][0].isoformat()}]
        broken_zones(zones,[],[dict(t=t,c=1.9),dict(t=t+timedelta(minutes=10),c=1.9)],self.rows[2][0])
        self.assertFalse(zones[0]["broken"])
    def test_failed_session_cannot_reenter(self):
        old={"session":"2026-12-14","pre_session":"2026-12-15","state":"failed"}
        fresh={"session":"2026-12-14","state":"ready"}
        self.assertIs(merge_result(old,fresh,"2026-12-14"),old)
        self.assertIs(merge_result(old,fresh,"2026-12-15"),fresh)
    def test_queue_retains_after_peak(self):
        queue={}
        retain_candidate(queue,"TEST","2026-12-14",80)
        retain_candidate(queue,"TEST","2026-12-14",0)
        self.assertEqual(queue["TEST"]["gain"],80)
        self.assertTrue(session_current("2026-12-14",self.now))
        self.assertFalse(session_current("2026-12-11",self.now))
    def test_only_premarket_gain_does_not_qualify(self):
        rows=list(self.rows)
        d=rows[0][0]
        rows[1]=(d+timedelta(minutes=5),2,2.4,2,2.35)
        rows[2]=(d+timedelta(minutes=10),2.35,2.5,2.3,2.4)
        self.assertIsNone(analyze("TEST",chart(rows),self.now))
    def test_early_approach_before_touch(self):
        t=self.rows[3][0]
        z={"low":2,"high":2}
        self.assertEqual(pre_stage([dict(t=t,o=2.12,h=2.14,l=2.06,c=2.08)],z),"approaching")
    def test_touch_and_wick_rejection_distinguished(self):
        t=self.rows[3][0]
        z={"low":2,"high":2}
        self.assertEqual(pre_stage([dict(t=t,o=2.07,h=2.08,l=2,c=2.01)],z),"testing")
        self.assertEqual(pre_stage([dict(t=t,o=2.04,h=2.09,l=2,c=2.07)],z),"rebound")
    def test_avoid_chasing_after_bounce(self):
        t=self.rows[3][0]
        z={"low":2,"high":2}
        self.assertEqual(pre_stage([dict(t=t,o=2.01,h=2.12,l=2,c=2.12)],z),"moved")
    def test_alert_age_and_session(self):
        row=analyze("TEST",chart(self.rows),self.now)
        self.assertEqual(current_alerts([row],self.now)[0]["state"],"ready")
        self.assertEqual(current_alerts([row],self.now+timedelta(minutes=25)),[])
        self.assertEqual(current_alerts([row],self.now+timedelta(days=1)),[])
    def test_stage_timestamp_stable(self):
        row=analyze("TEST",chart(self.rows),self.now)
        later=dict(row,stage_at=(self.now+timedelta(minutes=5)).isoformat())
        self.assertEqual(merge_result(row,later,row["session"])["stage_at"],row["stage_at"])
    def test_actual_resistance_and_target(self):
        r=analyze("TEST",chart(self.rows),self.now)
        self.assertTrue(r["resistances"])
        self.assertEqual(r["resistances"][0]["low"],3.3)
        self.assertAlmostEqual(r["target"],3.3*.995)
        self.assertTrue(any(z["high"]==4 for z in r["resistances"]))
        self.assertLessEqual(len(r["targets"]),3)
        self.assertTrue(all(x["price"]<x["resistance"]["low"] for x in r["targets"]))
        self.assertEqual(r["daily_resistance_status"],"unavailable")
    def test_no_invented_target_or_fourth_target(self):
        self.assertEqual(resistance_targets([],2),[])
        z=[{"low":p,"high":p} for p in (3,4,5,6)]
        self.assertEqual(len(resistance_targets(z,2)),3)
        self.assertEqual(resistance_targets([{"low":2,"high":2.01}],2),[])
    def test_confirmed_break_removes_resistance(self):
        t=self.rows[1][0]
        raw=[(2.8,3,2.7,2.8),(2.7,2.8,2.5,2.6),(3.1,3.3,3,3.2),(3.2,3.4,3.1,3.3),(2.9,3.5,2.5,2.7)]
        bars=[dict(t=t+timedelta(minutes=i*5),o=o,h=h,l=l,c=c) for i,(o,h,l,c) in enumerate(raw)]
        zones=resistance_zones(bars,[],[],2.7,t+timedelta(minutes=26))
        self.assertFalse(any(z["low"]<=3<=z["high"] for z in zones))
    def test_daily_candles_exclude_today_and_pre_split(self):
        t=self.rows[3][0]
        rows=[(t-timedelta(days=i),2,3,1,2) for i in (4,3,2,1,0)]
        split={"s":{"date":int((t-timedelta(days=3)).timestamp())}}
        d=daily_bars(chart(rows,split),self.now)
        self.assertEqual(len(d),2)
        self.assertTrue(all(b["t"].date()<self.now.date() for b in d))
    def test_missing_regular_close(self):
        self.assertIsNone(analyze("TEST",chart(self.rows[1:]),self.now))

if __name__=="__main__":
    unittest.main()
