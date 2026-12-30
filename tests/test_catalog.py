import json
import tempfile
import unittest
from pathlib import Path

from app import catalog, db


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_bundled_catalog_matches_vehicle_types(self):
        cat = catalog.load_catalog(self.dir)
        self.assertEqual(set(cat), set(db.VEHICLE_TYPES))
        self.assertIn("Camry", cat["car"]["Toyota"])
        self.assertIn("Monster", cat["motorcycle"]["Ducati"])

    def test_user_file_extends_without_duplicates(self):
        (self.dir / "catalog.json").write_text(json.dumps(
            {"car": {"Toyota": ["Camry", "Starlet"], "Koenigsegg": ["Jesko"]}, "boat": {"X": ["Y"]}}))
        cat = catalog.load_catalog(self.dir)
        self.assertEqual(cat["car"]["Toyota"].count("Camry"), 1)
        self.assertIn("Starlet", cat["car"]["Toyota"])
        self.assertEqual(cat["car"]["Koenigsegg"], ["Jesko"])
        self.assertNotIn("boat", cat)

    def test_bad_user_file_ignored(self):
        (self.dir / "catalog.json").write_text("{not json")
        self.assertIn("Toyota", catalog.load_catalog(self.dir)["car"])


if __name__ == "__main__":
    unittest.main()
