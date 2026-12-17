import unittest
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from rebound_performance import Ledger
NY=ZoneInfo("America/New_York")
class PerformanceTests(unittest.TestCase):
    def test_no_lookahead_or_duplicate(self):
        now=datetime(2026,12,17,7,52,tzinfo=NY)
        row={"symbol":"AMIX","state":"pullback","price":1.25,"last_bar":(now-timedelta(minutes=7)).isoformat(),"support":1.06,"stop":1.0494,"active_zone":{"low":1.06,"high":1.07}}
        ledger=Ledger()
        ledger.enroll(row,now)
        row["price"]=1.5
        ledger.enroll(row,now+timedelta(minutes=1))
        r=next(iter(ledger.records.values()))
        self.assertEqual(r["entry"]["price"],1.25)
        bars=[{"t":now.replace(minute=50),"h":9,"l":1,"c":1.2},{"t":now.replace(minute=55),"h":1.5,"l":1.04,"c":1.1},{"t":now.replace(hour=8,minute=0),"h":1.7,"l":1.1,"c":1.6}]
        ledger.ingest("AMIX",bars,now+timedelta(minutes=20))
        self.assertEqual(r["entry"]["high"],1.7)
        self.assertEqual(r["entry"]["bars"],2)
        self.assertIn("20",r["ambiguous"])
        self.assertIn("30",r["entry"]["hits"])
        self.assertNotIn("30",r["before_stop"])
        self.assertEqual(r["support_test"]["price"],1.1)
        ledger.ingest("AMIX",bars,now+timedelta(minutes=21))
        self.assertEqual(r["entry"]["bars"],2)
    def test_stale_and_restore(self):
        now=datetime(2026,12,17,7,52,tzinfo=NY)
        row={"symbol":"X","state":"detected","price":1,"last_bar":(now-timedelta(hours=12)).isoformat()}
        ledger=Ledger()
        ledger.enroll(row,now)
        self.assertEqual(ledger.records,{})
        row["last_bar"]=(now-timedelta(minutes=7)).isoformat()
        ledger.enroll(row,now)
        restored=Ledger(ledger.records)
        self.assertEqual(len(restored.public(now)),1)
        self.assertEqual(restored.public(now.replace(hour=10,minute=1))[0]["status"],"incomplete")
