import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from rebound_hunt import analyze, snapshot_candidates, aggregate, support_zones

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
    def test_no_incomplete_candle_confirmation(self):
        r=analyze("TEST",chart(self.rows),self.now-timedelta(minutes=5))
        self.assertNotEqual(r["state"],"ready")
    def test_split_rejected(self):
        split={"x":{"date":int(self.rows[3][0].timestamp())}}
        self.assertIsNone(analyze("TEST",chart(self.rows,split),self.now))
    def test_snapshot_only_prefilter(self):
        self.assertIn("TEST",snapshot_candidates({"tickers":[{"ticker":"TEST","day":{"h":4,"c":2},"prevDay":{"c":2}}]}))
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
        self.assertEqual(r["support_version"],2)
    def test_missing_regular_close(self):
        self.assertIsNone(analyze("TEST",chart(self.rows[1:]),self.now))

if __name__=="__main__":
    unittest.main()
