import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from research.passing_source_authorization import require_authorized_tracking


class PassingSourceAuthorizationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.input = self.path / "synthetic.csv"
        self.input.write_text("synthetic fixture")
        self.manifest = self.path / "source.json"
        self.data = dict(provider="Synthetic fixture", source_url="https://example.test/fixture",
                         rights_evidence="generated fixture only", owner_approval_reference="unit-test",
                         rights_review_status="VERIFIED_FOR_INTENDED_USE",
                         retrieved_at_utc="2026-12-16T17:00:00Z",
                         input_sha256=hashlib.sha256(self.input.read_bytes()).hexdigest())

    def validate(self, **kwargs):
        self.manifest.write_text(json.dumps({**self.data, **kwargs}))
        return require_authorized_tracking(self.manifest, self.input)

    def test_valid_synthetic_manifest(self):
        self.assertEqual(self.validate()["provider"], "Synthetic fixture")

    def test_nba_public_source_blocked(self):
        for url in ("https://www.nba.com/stats/players/passing", "https://stats.nba.com/stats/league", "https://nba.com./stats"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.validate(source_url=url)

    def test_missing_or_unapproved(self):
        for changes in ({"rights_review_status": "UNKNOWN"}, {"owner_approval_reference": ""}, {"rights_evidence": ""},
                        {"retrieved_at_utc": "2026-12-16"}, {"source_url": "http://example.test"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.validate(**changes)
        self.manifest.unlink()
        with self.assertRaises(ValueError):
            require_authorized_tracking(self.manifest, self.input)

    def test_hash_match(self):
        with self.assertRaises(ValueError):
            self.validate(input_sha256="other")


if __name__ == "__main__":
    unittest.main()
