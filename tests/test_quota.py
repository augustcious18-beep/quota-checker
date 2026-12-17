import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import quota


def at(text):
    return quota.parse_time(text)


CONFIG = {
    "services": {
        "gemini": {"label": "Gemini", "limit": 100, "unit": "persen",
                   "window_hours": 5, "warn_at_percent": 80},
        "muse": {"label": "Muse", "limit": 1000, "unit": "token-ribu",
                 "window_hours": 168, "warn_at_percent": 80},
    }
}


def rows(*items):
    out = []
    for item in items:
        row = dict(item)
        row["_time"] = at(row["at"])
        out.append(row)
    out.sort(key=lambda r: r["_time"])
    return out


class StatusTest(unittest.TestCase):
    def test_rolling_window_drops_old_events(self):
        data = rows(
            {"type": "use", "service": "gemini", "amount": 40,
             "at": "2026-12-17T08:00:00+07:00"},
            {"type": "use", "service": "gemini", "amount": 25,
             "at": "2026-12-17T12:00:00+07:00"},
        )
        st = quota.compute_status(CONFIG, data, "gemini", at("2026-12-17T13:30:00+07:00"))
        # Jendela 5 jam dari 08:30: catatan 08:00 sudah keluar.
        self.assertEqual(st.used, 25)
        self.assertEqual(st.remaining, 75)
        self.assertEqual(st.level, "aman")

    def test_snapshot_overrides_earlier_events(self):
        data = rows(
            {"type": "use", "service": "gemini", "amount": 10,
             "at": "2026-12-17T10:00:00+07:00"},
            {"type": "snapshot", "service": "gemini", "remaining_percent": 30,
             "at": "2026-12-17T11:00:00+07:00"},
            {"type": "use", "service": "gemini", "amount": 5,
             "at": "2026-12-17T11:30:00+07:00"},
        )
        st = quota.compute_status(CONFIG, data, "gemini", at("2026-12-17T12:00:00+07:00"))
        self.assertEqual(st.used, 75)  # 70 dari snapshot + 5 sesudahnya
        self.assertEqual(st.basis, "snapshot+catatan")

    def test_warn_and_empty_levels(self):
        data = rows({"type": "use", "service": "gemini", "amount": 85,
                     "at": "2026-12-17T12:00:00+07:00"})
        st = quota.compute_status(CONFIG, data, "gemini", at("2026-12-17T12:30:00+07:00"))
        self.assertEqual(st.level, "waspada")
        data = rows({"type": "use", "service": "gemini", "amount": 120,
                     "at": "2026-12-17T12:00:00+07:00"})
        st = quota.compute_status(CONFIG, data, "gemini", at("2026-12-17T12:30:00+07:00"))
        self.assertEqual(st.level, "habis")
        self.assertEqual(st.remaining, 0)

    def test_next_relief_and_burn_rate(self):
        data = rows(
            {"type": "use", "service": "gemini", "amount": 20,
             "at": "2026-12-17T10:00:00+07:00"},
            {"type": "use", "service": "gemini", "amount": 20,
             "at": "2026-12-17T12:00:00+07:00"},
        )
        st = quota.compute_status(CONFIG, data, "gemini", at("2026-12-17T12:00:00+07:00"))
        self.assertEqual(st.next_relief_at, at("2026-12-17T15:00:00+07:00"))
        self.assertEqual(st.relief_amount, 20)
        self.assertAlmostEqual(st.burn_per_hour, 20.0)
        self.assertEqual(st.eta_empty_at, at("2026-12-17T15:00:00+07:00"))

    def test_other_service_ignored_and_unknown_service(self):
        data = rows({"type": "use", "service": "muse", "amount": 500,
                     "at": "2026-12-17T12:00:00+07:00"})
        st = quota.compute_status(CONFIG, data, "gemini", at("2026-12-17T12:30:00+07:00"))
        self.assertEqual(st.used, 0)
        with self.assertRaises(SystemExit):
            quota.compute_status(CONFIG, data, "tidak-ada", at("2026-12-17T12:30:00+07:00"))


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = str(Path(self.tmp.name) / "config.json")
        self.log = str(Path(self.tmp.name) / "log.jsonl")
        Path(self.config).write_text(json.dumps(CONFIG))

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv):
        return quota.main(["--config", self.config, "--log", self.log, *argv])

    def test_add_snapshot_status_check_plan(self):
        self.assertEqual(self.run_cli(
            "add", "gemini", "30", "--at", "2026-12-17T10:00:00+07:00"), 0)
        self.assertEqual(self.run_cli(
            "snapshot", "gemini", "--remaining-percent", "50",
            "--at", "2026-12-17T11:00:00+07:00"), 0)
        self.assertEqual(self.run_cli(
            "status", "gemini", "--now", "2026-12-17T12:00:00+07:00", "--json"), 0)
        self.assertEqual(self.run_cli(
            "check", "gemini", "--now", "2026-12-17T12:00:00+07:00"), 0)
        self.assertEqual(self.run_cli(
            "plan", "gemini", "--cost-per-session", "10",
            "--now", "2026-12-17T12:00:00+07:00"), 0)

    def test_check_exit_codes(self):
        self.run_cli("add", "gemini", "90", "--at", "2026-12-17T12:00:00+07:00")
        self.assertEqual(self.run_cli(
            "check", "gemini", "--now", "2026-12-17T12:30:00+07:00"), 2)

    def test_import_csv(self):
        csv_path = Path(self.tmp.name) / "lama.csv"
        csv_path.write_text(
            "at,service,amount,note\n"
            "2026-12-17T10:00:00+07:00,gemini,15,sesi pagi\n"
            "2026-12-17T11:00:00+07:00,muse,100,\n"
        )
        self.assertEqual(self.run_cli("import-csv", str(csv_path)), 0)
        self.assertEqual(len(quota.read_log(Path(self.log))), 2)

    def test_init_does_not_overwrite(self):
        self.assertEqual(self.run_cli("init"), 1)

    def test_presets_are_generic_and_init_uses_them(self):
        self.assertEqual(set(quota.PRESETS),
                         {"jendela-5-jam", "jendela-7-hari", "gabungan"})
        five = quota.PRESETS["jendela-5-jam"]["services"]["layanan-5-jam"]
        week = quota.PRESETS["jendela-7-hari"]["services"]["layanan-7-hari"]
        self.assertEqual(five["window_hours"], 5)
        self.assertEqual(week["window_hours"], 168)
        fresh = str(Path(self.tmp.name) / "fresh.json")
        self.assertEqual(
            quota.main(["--config", fresh, "--log", self.log,
                        "init", "--preset", "jendela-5-jam"]), 0)
        written = json.loads(Path(fresh).read_text())
        self.assertEqual(list(written["services"]), ["layanan-5-jam"])
        self.assertEqual(self.run_cli("presets"), 0)


class SnapshotStaleTest(unittest.TestCase):
    def test_fresh_snapshot_not_stale(self):
        data = rows({"type": "snapshot", "service": "gemini",
                     "remaining_percent": 64,
                     "at": "2026-12-17T11:00:00+07:00"})
        st = quota.compute_status(CONFIG, data, "gemini",
                                  at("2026-12-17T12:00:00+07:00"))
        self.assertFalse(st.snapshot_stale)
        self.assertIsNone(quota.snapshot_reminder(st))

    def test_old_snapshot_is_stale_with_reminder(self):
        # Default ambang basi gemini (jendela 5 jam) = 2,5 jam.
        data = rows({"type": "snapshot", "service": "gemini",
                     "remaining_percent": 64,
                     "at": "2026-12-17T08:00:00+07:00"})
        st = quota.compute_status(CONFIG, data, "gemini",
                                  at("2026-12-17T12:00:00+07:00"))
        self.assertTrue(st.snapshot_stale)
        self.assertAlmostEqual(st.snapshot_age_hours, 4.0)
        self.assertIn("pengingat", quota.snapshot_reminder(st))
        self.assertTrue(st.to_dict()["snapshot_stale"])

    def test_no_snapshot_is_stale_and_custom_threshold(self):
        st = quota.compute_status(CONFIG, [], "gemini",
                                  at("2026-12-17T12:00:00+07:00"))
        self.assertTrue(st.snapshot_stale)
        self.assertIn("belum pernah snapshot", quota.snapshot_reminder(st))
        config = {"services": {"gemini": dict(
            CONFIG["services"]["gemini"], snapshot_stale_after_hours=1)}}
        data = rows({"type": "snapshot", "service": "gemini",
                     "remaining_percent": 64,
                     "at": "2026-12-17T10:30:00+07:00"})
        st = quota.compute_status(config, data, "gemini",
                                  at("2026-12-17T12:00:00+07:00"))
        self.assertTrue(st.snapshot_stale)

    def test_check_require_fresh_snapshot_exit_4(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = str(Path(tmp) / "config.json")
            log = str(Path(tmp) / "log.jsonl")
            Path(config).write_text(json.dumps(CONFIG))
            base = ["--config", config, "--log", log]
            # Belum ada snapshot: check biasa 0, dengan syarat segar 4.
            self.assertEqual(quota.main(
                [*base, "check", "gemini",
                 "--now", "2026-12-17T12:00:00+07:00"]), 0)
            self.assertEqual(quota.main(
                [*base, "check", "gemini", "--require-fresh-snapshot",
                 "--now", "2026-12-17T12:00:00+07:00"]), 4)
            quota.main([*base, "snapshot", "gemini",
                        "--remaining-percent", "64",
                        "--at", "2026-12-17T11:30:00+07:00"])
            self.assertEqual(quota.main(
                [*base, "check", "gemini", "--require-fresh-snapshot",
                 "--now", "2026-12-17T12:00:00+07:00"]), 0)


if __name__ == "__main__":
    unittest.main()
