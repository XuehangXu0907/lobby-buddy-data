import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import winrates  # noqa: E402


def table(count=120, **changes):
    """A synthetic table in the plugin's format; no real data."""
    champions = {str(i): {"win": 50.0, "pick": 1.0} for i in range(1, count + 1)}
    champions.update(changes)
    return {"source": "test", "credit": "test", "patch": "16.23", "date": "2026-12-09", "champions": champions}


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


class CheckTests(unittest.TestCase):
    def test_a_full_table_passes(self):
        self.assertIsNone(winrates.check(encode(table())))
        self.assertIsNone(winrates.check(encode(table(count=100))))

    def test_fewer_than_100_usable_champions_fail(self):
        self.assertIn("99 usable", winrates.check(encode(table(count=99))))
        bad = {"abc": {"win": 50, "pick": 1}, "0": {"win": 50, "pick": 1}, "-3": {"win": 50, "pick": 1},
               "500": {"win": "50", "pick": 1}, "501": {"pick": 1}, "502": [50, 1], "503": {"win": 150, "pick": 1},
               "504": {"win": True, "pick": 1}}
        self.assertIn("99 usable", winrates.check(encode(table(count=99, **bad))))

    def test_not_json_or_wrong_shape_fails(self):
        for data in (b"", b"not json", b"[]", b"null", encode({"champions": []}), b"\xff\xfe"):
            self.assertIsNotNone(winrates.check(data), data)

    def test_an_oversized_file_fails(self):
        self.assertIn("larger", winrates.check(encode(table()) + b" " * winrates.MAX_BYTES))

    def test_main_exit_codes(self):
        with tempfile.TemporaryDirectory() as folder:
            good, bad = Path(folder, "good.json"), Path(folder, "bad.json")
            good.write_bytes(encode(table()))
            bad.write_bytes(encode(table(count=10)))
            self.assertEqual(winrates.main(["winrates.py", str(good)]), 0)
            self.assertEqual(winrates.main(["winrates.py", str(bad)]), 1)
            self.assertEqual(winrates.main(["winrates.py"]), 2)


if __name__ == "__main__":
    unittest.main()
