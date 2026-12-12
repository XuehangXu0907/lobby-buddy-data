import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import fetch  # noqa: E402
import winrates  # noqa: E402


def table(count=120, **changes):
    """A synthetic table in the plugin's format; no real data."""
    champions = {str(i): {"win": 50.0, "pick": 1.0} for i in range(1, count + 1)}
    champions.update(changes)
    return {"source": "test", "credit": "test", "patch": "16.23", "date": "2026-12-09", "champions": champions}


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def items(count=160, games=10_000, wins=5_000):
    """Synthetic resg champion items (id, alias, tm, wm); no real data."""
    return [{"id": i, "alias": f"C{i}", "tm": games, "wm": wins, "wr": wins / games} for i in range(1, count + 1)]


def resg_zip(version, champion_items):
    """A zip shaped like the mirror's resg-<version>.zip, holding only champions.js."""
    module = "export default " + json.dumps({"items": champion_items, "total": len(champion_items)}) + ";"
    return fetch._pack({f"api/v1/versions/{version}/champions.js": module.encode("utf-8")})


def mirror(versions, checked="2026-12-20T00:00:00Z"):
    """(manifest, zips by asset name) for [(version, collectedAt, items[, firstSeenAt])], newest first,
    checked at `checked` (by default long after 16.24's 7th day)."""
    entries, zips = [], {}
    for version, collected, champion_items, *first_seen in versions:
        data = resg_zip(version, champion_items)
        asset = f"resg-{version}.zip"
        zips[asset] = data
        entries.append({"version": version, "collectedAt": collected, "asset": asset,
                        "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "missing": []})
        if first_seen:
            entries[-1]["firstSeenAt"] = first_seen[0]
    return {"schema": 1, "checkedAt": checked, "versions": entries}, zips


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


class RatesTests(unittest.TestCase):
    def test_win_rate_is_wins_over_games_and_pick_rate_the_share_of_games(self):
        champion_items = items(count=158)
        # 1,600,000 champion games are 160,000 games (ten champions each).
        # 2,000 of them is 1.25 % (shown 1.3), 1,234 wins 61.7 %.
        champion_items.append({"id": 157, "alias": "Yasuo", "tm": 2_000, "wm": 1_234})
        champion_items.append({"id": 4, "alias": "TwistedFate", "tm": 18_000, "wm": 9_001})
        champions, games = winrates.rates(champion_items)
        self.assertEqual(games, 160_000)
        self.assertEqual(champions["157"], {"win": 61.7, "pick": 1.3})
        self.assertEqual(champions["4"], {"win": 50.0, "pick": 11.3})
        self.assertEqual(champions["1"], {"win": 50.0, "pick": 6.3})

    def test_rates_round_half_up_to_one_decimal(self):
        champion_items = items(count=150, games=9_000)
        champion_items.append({"id": 900, "alias": "Half", "tm": 2_000, "wm": 1_001})  # 50.05 %
        champions, _ = winrates.rates(champion_items)
        self.assertEqual(champions["900"]["win"], 50.1)

    def test_champions_under_1000_games_are_left_out_but_count_in_the_games(self):
        champion_items = items(count=150)
        champion_items.append({"id": 901, "alias": "Rare", "tm": 999, "wm": 999})
        champions, games = winrates.rates(champion_items)
        self.assertNotIn("901", champions)
        self.assertEqual(games, (150 * 10_000 + 999) / 10)

    def test_malformed_items_are_left_out(self):
        champion_items = items(count=150)
        champion_items += [{"id": 0, "tm": 5_000, "wm": 1}, {"id": True, "tm": 5_000, "wm": 1},
                           {"id": "7", "tm": 5_000, "wm": 1}, {"id": 902, "tm": 5_000, "wm": 5_001},
                           {"id": 903, "tm": "5000", "wm": 1}, {"id": 904, "tm": 5_000}, "x"]
        champions, _ = winrates.rates(champion_items)
        self.assertEqual(sorted(champions, key=int), [str(i) for i in range(1, 151)])


class BuildTests(unittest.TestCase):
    def test_the_newest_version_with_enough_games_and_the_credit(self):
        manifest, zips = mirror([("16.24", "2026-12-10T19:21:57.692Z", items(games=10_000)),
                                 ("16.23", "2026-12-08T19:06:07.208Z", items(games=90_000))])
        data = winrates.build(manifest, zips.get)
        self.assertEqual(data["source"], "resg.top")
        self.assertEqual(data["credit"], "数据来源：resg.top")
        self.assertEqual(data["url"], "https://resg.top/")
        self.assertEqual(data["patch"], "16.24")
        # 19:21 UTC is 03:21 the next morning in Beijing.
        self.assertEqual(data["date"], "2026-12-11")
        self.assertEqual(data["collectedAt"], "2026-12-10T19:21:57.692Z")
        self.assertEqual(data["games"], 160_000)
        self.assertIn("resg-16.24.zip", data["note"])
        self.assertEqual(len(data["champions"]), 160)
        self.assertEqual(data["champions"]["1"], {"win": 50.0, "pick": 6.3})
        self.assertIsNone(winrates.check(winrates.format_data(data)))

    def test_before_the_new_patchs_seventh_day_the_one_before_is_used(self):
        # 16.24 began when 16.23 stopped growing (2026-12-08 19:06:07 UTC); its 7th day starts six days later.
        manifest, zips = mirror([("16.24", "2026-12-10T19:21:57.692Z", items(games=90_000)),
                                 ("16.23", "2026-12-08T19:06:07.208Z", items(games=90_000, wins=40_500))],
                                checked="2026-12-14T19:06:07.207Z")
        data = winrates.build(manifest, zips.get)
        self.assertEqual([data["patch"], data["date"], data["games"]], ["16.23", "2026-12-09", 1_440_000])
        self.assertEqual(data["champions"]["1"]["win"], 45.0)

    def test_from_the_new_patchs_seventh_day_it_is_used_even_with_few_games(self):
        manifest, zips = mirror([("16.24", "2026-12-14T18:00:00Z", items(games=6_000)),
                                 ("16.23", "2026-12-08T19:06:07.208Z", items(games=90_000))],
                                checked="2026-12-14T19:06:07.208Z")
        data = winrates.build(manifest, zips.get)
        self.assertEqual([data["patch"], data["games"]], ["16.24", 96_000])

    def test_a_new_patch_first_seen_before_the_old_one_stopped_counts_from_its_first_sighting(self):
        # 16.23 still grows after 16.24 appeared (2026-12-09 02:07): the 7th day starts 2026-12-15 02:07.
        versions = [("16.24", "2026-12-14T18:00:00Z", items(games=6_000), "2026-12-09T02:07:00Z"),
                    ("16.23", "2026-12-14T12:00:00Z", items(games=90_000))]
        for checked, patch in (("2026-12-15T02:06:59Z", "16.23"), ("2026-12-15T02:07:00Z", "16.24")):
            manifest, zips = mirror(versions, checked=checked)
            self.assertEqual(winrates.build(manifest, zips.get)["patch"], patch, checked)

    def test_a_first_sighting_after_the_old_patch_stopped_changes_nothing(self):
        manifest, zips = mirror([("16.24", "2026-12-10T19:21:57.692Z", items(games=90_000), "2026-12-10T02:07:00Z"),
                                 ("16.23", "2026-12-08T19:06:07.208Z", items(games=90_000))],
                                checked="2026-12-14T19:06:07.208Z")
        self.assertEqual(winrates.build(manifest, zips.get)["patch"], "16.24")

    def test_without_a_check_time_nothing_is_published(self):
        manifest, zips = mirror([("16.24", "2026-12-10T19:21:57.692Z", items(games=10_000))])
        del manifest["checkedAt"]
        with self.assertRaises(KeyError):
            winrates.build(manifest, zips.get)

    def test_versions_are_taken_newest_first_by_collected_time(self):
        manifest, zips = mirror([("16.23", "2026-12-08T19:06:07.208Z", items(games=90_000)),
                                 ("16.24", "2026-12-10T19:21:57.692Z", items(games=10_000))])
        self.assertEqual(winrates.build(manifest, zips.get)["patch"], "16.24")

    def test_a_single_version_is_used_at_once(self):
        manifest, zips = mirror([("16.24", "2026-12-10T19:21:57.692Z", items(games=6_000))],
                                checked="2026-12-10T20:00:00Z")
        self.assertEqual(winrates.build(manifest, zips.get)["patch"], "16.24")

    def test_no_version_publishes_nothing(self):
        manifest, zips = mirror([])
        with self.assertRaisesRegex(ValueError, "no mirrored version"):
            winrates.build(manifest, zips.get)

    def test_too_few_champions_publishes_nothing(self):
        manifest, zips = mirror([("16.24", "2026-12-10T19:21:57.692Z", items(count=149, games=10_000))])
        with self.assertRaisesRegex(ValueError, "149 champions"):
            winrates.build(manifest, zips.get)

    def test_a_zip_that_differs_from_the_manifest_or_is_missing_publishes_nothing(self):
        manifest, zips = mirror([("16.24", "2026-12-10T19:21:57.692Z", items(games=10_000))])
        zips["resg-16.24.zip"] = resg_zip("16.24", items(games=20_000))
        with self.assertRaisesRegex(ValueError, "sha256"):
            winrates.build(manifest, zips.get)
        with self.assertRaisesRegex(ValueError, "resg-16.24.zip"):
            winrates.build(manifest, {}.get)


class FormatTests(unittest.TestCase):
    def test_valid_json_one_line_per_field_and_champion(self):
        manifest, zips = mirror([("16.24", "2026-12-10T19:21:57.692Z", items(count=150, games=10_000))])
        data = winrates.build(manifest, zips.get)
        text = winrates.format_data(data).decode("utf-8")
        self.assertEqual(json.loads(text), data)
        self.assertIn('\n  "credit": "数据来源：resg.top",\n', text)
        self.assertIn('\n    "1": {"win":50.0,"pick":6.7},\n', text)
        self.assertTrue(text.endswith('\n    "150": {"win":50.0,"pick":6.7}\n  }\n}\n'))


class MainTests(unittest.TestCase):
    def test_writes_the_file_from_the_zips_folder_or_leaves_none(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            manifest, zips = mirror([("16.24", "2026-12-10T19:21:57.692Z", items(games=10_000))])
            (folder / "manifest.json").write_text(json.dumps(manifest), "utf-8")
            for name, data in zips.items():
                (folder / name).write_bytes(data)
            out = folder / "winrates.json"
            args = ["--manifest", str(folder / "manifest.json"), "--zips", str(folder), "--out", str(out)]
            self.assertEqual(winrates.main(args), 0)
            self.assertIsNone(winrates.check(out.read_bytes()))
            self.assertEqual(json.loads(out.read_text("utf-8"))["patch"], "16.24")
            out.unlink()
            (folder / "resg-16.24.zip").unlink()
            self.assertEqual(winrates.main(args), 1)
            self.assertFalse(out.exists())
            self.assertEqual(list(folder.glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
