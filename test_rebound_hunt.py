import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from rebound_hunt import analyze, snapshot_candidates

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
    def test_missing_regular_close(self):
        self.assertIsNone(analyze("TEST",chart(self.rows[1:]),self.now))

if __name__=="__main__":
    unittest.main()
