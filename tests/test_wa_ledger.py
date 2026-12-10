"""Run: python3 -m unittest discover -s tests -v"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "wa-ledger" / "scripts"
EXAMPLE = ROOT / "examples" / "dapur-bu-sari"
sys.path.insert(0, str(SCRIPTS))

from wa_common import classify, detect_date_order, find_amounts, parse_dt, redact, split_records  # noqa: E402


def amounts(text):
    return [a["value"] for a in find_amounts(text)]


class Money(unittest.TestCase):
    def test_indonesian_formats(self):
        cases = {
            "nastar 125rb kak": [125000], "Rp 85.000,- per toples": [85000], "Rp85.000,00": [85000],
            "totalnya Rp1.250.000": [1250000], "dp 250k dulu": [250000], "1,5jt aja": [1500000],
            "harga 1.5 juta": [1500000], "IDR 90.000": [90000], "sisa 175.000": [175000],
            "ongkir 15000 ya": [15000], "@85.000": [85000],
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(amounts(text), want)

    def test_not_money(self):
        for text in ("jam 14.30 ya", "no hp 081234567890", "kirim 3 toples", "500gr", "dp 50% dulu", "tgl 12"):
            with self.subTest(text=text):
                self.assertEqual(amounts(text), [])


class Formats(unittest.TestCase):
    def test_headers(self):
        text = (
            "01/12/26 09.12 - Rina: halo\nbaris kedua\n"
            "[03/12/26 10.15.22] Pak Hendra: pagi\n"
            "12/5/26, 7:42 PM - +62 812: hi\n"
            "2026-12-05 19:42 - Budi: ok\n"
        )
        recs = split_records(text)
        self.assertEqual(len(recs), 4)
        self.assertEqual(recs[0].rest, "Rina: halo\nbaris kedua")

    def test_ambiguous_early_december_is_resolved_by_span(self):
        # 12/5, 12/6, 12/9 could be May/June/Sept (d/m) or 5/6/9 Dec (m/d): Dec is the tight span
        self.assertEqual(detect_date_order(["12/5/26", "12/6/26", "12/9/26"]), "mdy")
        self.assertEqual(detect_date_order(["01/12/26", "02/12/26", "09/12/26"]), "dmy")
        self.assertEqual(detect_date_order(["25/12/26"]), "dmy")
        self.assertEqual(detect_date_order(["12/25/26"]), "mdy")

    def test_time_parsing(self):
        self.assertEqual(parse_dt("12/5/26", "7:42 PM".replace(" ", " "), "mdy").isoformat(), "2026-12-05T19:42:00")
        self.assertEqual(parse_dt("01/12/26", "09.12", "dmy").hour, 9)
        self.assertEqual(parse_dt("01/12/26", "12:05 a.m.", "dmy").hour, 0)

    def test_classify(self):
        self.assertEqual(classify("A: <Media tidak disertakan>")[2], "media")
        self.assertEqual(classify("A: <attached: 0009-PHOTO-2026.jpg>")[2], "image")
        self.assertEqual(classify("A: Pesan ini telah dihapus")[2], "deleted")
        self.assertTrue(classify("A: ok <Pesan ini diedit>")[3])
        self.assertEqual(classify("Sari membuat grup \"PO\"")[2], "system")

    def test_redact(self):
        out = redact("tf ke BCA 1234567890 a/n Sari, wa 0812-3456-7890, sari@mail.com")
        self.assertNotIn("1234567890", out)
        self.assertNotIn("3456", out)
        self.assertNotIn("sari@mail.com", out)
        self.assertIn("7890", out)  # last digits kept so the seller can still tell numbers apart


class EndToEnd(unittest.TestCase):
    """Parse the sample exports, validate the sample ledger, render the report."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_script(self, *args, ok=(0,)):
        r = subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True)
        self.assertIn(r.returncode, ok, r.stdout + r.stderr)
        return r.stdout

    def test_pipeline(self):
        out = self.run_script(SCRIPTS / "wa_parse.py", EXAMPLE / "exports", "-o", self.tmp)
        self.assertIn("Seller: Dapur Bu Sari", out)
        msgs = [json.loads(l) for l in (self.tmp / "messages.jsonl").read_text().splitlines()]
        self.assertEqual(len(msgs), 63)
        sig = json.loads((self.tmp / "signals.json").read_text())
        self.assertEqual({w["customer"] for w in sig["waiting_for_reply"]}, {"Mbak Dewi", "Ko Andre"})

        shutil.copy(EXAMPLE / "workspace" / "ledger.json", self.tmp / "ledger.json")
        self.run_script(SCRIPTS / "validate.py", self.tmp)
        ck = json.loads((self.tmp / "ledger.checked.json").read_text())
        t = ck["totals"]
        self.assertEqual((t["booked"], t["collected"], t["to_verify"], t["outstanding"]),
                         (5435000, 2815000, 505000, 2620000))
        status = {o["id"]: o["status"] for o in ck["orders"]}
        self.assertEqual(status, {"ORD-01": "paid", "ORD-02": "cancelled", "ORD-03": "paid", "ORD-04": "paid",
                                  "ORD-05": "unpaid", "ORD-06": "claimed", "ORD-07": "partial", "ORD-08": "unpaid"})
        self.assertEqual(ck["capacity_report"][0]["over_by"], 3)

        self.run_script(SCRIPTS / "render.py", self.tmp, "--lang", "id")
        html = (self.tmp / "report.html").read_text()
        self.assertIn("Rp2.620.000", html)
        self.assertIn("CEK MUTASI", html)

    def test_validator_rejects_invented_evidence_and_overrules_status(self):
        self.run_script(SCRIPTS / "wa_parse.py", EXAMPLE / "exports", "-o", self.tmp)
        ledger = json.loads((EXAMPLE / "workspace" / "ledger.json").read_text())
        o = ledger["orders"][5]  # Mbak Dewi: claimed only
        o["status"] = "paid"
        o["payments"][0]["evidence"].append("m9999")
        o["items"][0]["unit_price"] = 99000  # a price nobody wrote
        (self.tmp / "ledger.json").write_text(json.dumps(ledger))
        out = self.run_script(SCRIPTS / "validate.py", self.tmp, ok=(1,))
        self.assertIn("m9999", out)
        self.assertIn("status 'paid' → 'claimed'", out)
        self.assertIn("Rp99.000 is not written", out)


if __name__ == "__main__":
    unittest.main()
