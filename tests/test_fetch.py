import contextlib
import hashlib
import http.client
import io
import json
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import fetch  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "resg"
NOW = datetime(2026, 12, 10, 2, 7, 0, tzinfo=timezone.utc)
NOW_ISO = "2026-12-10T02:07:00Z"


def read_zip(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


class ParseModuleTests(unittest.TestCase):
    def test_parse_module_accepts_semicolon_and_whitespace(self):
        self.assertEqual(fetch.parse_module('  export default {"a": [1, 2]} ;\n'), {"a": [1, 2]})
        self.assertEqual(fetch.parse_module('export default [1]'), [1])

    def test_parse_module_rejects_missing_prefix(self):
        with self.assertRaises(ValueError):
            fetch.parse_module('{"a": 1}')
        with self.assertRaises(ValueError):
            fetch.parse_module('export default {oops;')


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.source = fetch.DirSource(FIXTURES)
        small = patch.object(fetch, "MIN_SHOP_CHAMPIONS", 2)
        small.start()
        self.addCleanup(small.stop)

    def test_build_packs_newest_two_versions_with_resg_paths(self):
        r = fetch.build(self.source, {}, NOW, {})
        self.assertEqual(sorted(r.changed), ["resg-16.23.zip", "resg-16.24.zip"])
        self.assertEqual(r.manifest["checkedAt"], NOW_ISO)
        names = set(read_zip(r.files["resg-16.24.zip"]))
        self.assertEqual(names, {
            "api/v1/versions/16.24/champions.js",
            "api/v1/versions/16.24/augments.js",
            "api/v1/versions/16.24/champions/1.js",
            "api/v1/versions/16.24/champions/2.js",
            "api/v1/versions/16.24/champions/2.ac.js",
        })
        entries = read_zip(r.files["resg-16.23.zip"])
        self.assertEqual(len(entries), 6)
        for name, data in entries.items():
            self.assertEqual(data, (FIXTURES / name).read_bytes())
        self.assertEqual(r.files["versions.js"], (FIXTURES / "api/v1/versions.js").read_bytes())

    def test_build_skips_unchanged_versions(self):
        first = fetch.build(self.source, {}, NOW, {})
        later = datetime(2026, 12, 11, 2, 7, 0, tzinfo=timezone.utc)
        r = fetch.build(self.source, first.manifest, later, self.present_of(first))
        self.assertEqual(r.changed, [])
        self.assertEqual(r.obsolete, [])
        self.assertEqual(r.manifest["versions"], first.manifest["versions"])
        self.assertEqual(r.manifest["checkedAt"], "2026-12-11T02:07:00Z")
        self.assertEqual(set(r.files), {"versions.js"})

    def complete_roster(self, root):
        # The shared fixture deliberately omits a regular champion module.
        (root / "api/v1/versions/16.24/champions/1.ac.js").write_text(
            'export default {"id":1,"augments":[]};', "utf-8")

    def top10(self, root, stamp, corrupt=None):
        dest = root / "api/v1/skill/16.24"
        (dest / "top10/champions").mkdir(parents=True, exist_ok=True)

        def write(name, obj):
            (dest / name).write_text("export default " + json.dumps(obj) + ";", "utf-8")

        sample = {"champions": 2, "totalGames": 25}
        write("meta.js", {"version": "16.24", "generatedAt": stamp,
                          "bands": {"top10": sample}})
        heroes = [{"id": i, "skillBand": "top10", "tm": 9} for i in (1, 2)]
        write("top10/champions.js", {"skillBand": "top10", "items": heroes, "sample": sample})
        path = [3031, 3085, 3036, 3072, 3078]
        for hero in heroes:
            combos = {str(n): [[path[n - 1], path[:n], 9, 5, 5556]] for n in range(1, 6)}
            doc = {"champion": hero, "skillBand": "top10",
                   "si": [[1, [1036], 9, 5, 5556]], "b": {"BOOTS": [[1, [3111], 9, 5, 5556]]},
                   "ia": {"items": [[3031, 9, 5, 5556]], "combos": combos,
                          "coverage": {"summarySamples": 9, "generatedAt": stamp}}}
            if hero["id"] == 2 and corrupt:
                corrupt(doc)
            write(f"top10/champions/{hero['id']}.js", doc)

    def test_skill_updates_without_changing_ordinary_modules(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "resg"
            shutil.copytree(FIXTURES, root)
            source = fetch.DirSource(root)
            self.complete_roster(root)
            old = fetch.build(source, {}, NOW, {})
            self.top10(root, NOW_ISO)
            new = fetch.build(source, old.manifest, NOW, self.present_of(old))
            first = new.manifest["versions"][0]
            shop = first["shopTop10"]
            self.assertEqual(new.changed, [shop["asset"]])
            self.assertEqual(shop["generatedAt"], NOW_ISO)
            self.assertEqual(shop["champions"], 2)
            self.assertEqual(first["sha256"], old.manifest["versions"][0]["sha256"])
            self.assertNotIn(first["asset"], new.files)
            content = new.files[shop["asset"]]
            self.assertEqual(len(content), shop["size"])
            self.assertEqual(hashlib.sha256(content).hexdigest(), shop["sha256"])
            current = read_zip(content)
            self.assertIn("api/v1/skill/16.24/top10/champions/2.js", current)
            self.assertTrue(all(n.startswith("api/v1/skill/16.24/") for n in current))
            self.assertFalse(fetch.build(source, new.manifest, NOW, self.present_of(new)).changed)
            self.top10(root, "2026-12-11T01:00:00Z", lambda doc: doc.update(skillBand="top40"))
            with contextlib.redirect_stderr(io.StringIO()):
                rejected = fetch.build(source, new.manifest, NOW, self.present_of(new))
            self.assertEqual(rejected.manifest["versions"], new.manifest["versions"])
            self.assertFalse(rejected.changed)
            self.top10(root, "2026-12-11T01:00:00Z")
            updated = fetch.build(source, new.manifest, NOW, self.present_of(new))
            second = updated.manifest["versions"][0]["shopTop10"]
            self.assertEqual(updated.changed, [second["asset"]])
            self.assertEqual(second["generatedAt"], "2026-12-11T01:00:00Z")
            self.assertNotEqual(second["asset"], shop["asset"])
            self.assertEqual(updated.obsolete, [shop["asset"]])
            present = self.present_of(updated)
            present[second["asset"]] -= 1
            repaired = fetch.build(source, updated.manifest, NOW, present)
            self.assertEqual(repaired.changed, [second["asset"]])
            self.assertEqual(repaired.files[second["asset"]], updated.files[second["asset"]])
            self.assertFalse(repaired.obsolete)

    def test_incomplete_skill_index_never_mixes_with_full_sample(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "resg"
            shutil.copytree(FIXTURES, root)
            self.complete_roster(root)
            self.top10(root, NOW_ISO, lambda doc: doc["ia"]["coverage"].update(generatedAt="old"))
            with contextlib.redirect_stderr(io.StringIO()):
                result = fetch.build(fetch.DirSource(root), {}, NOW, {})
            self.assertNotIn("shopTop10", result.manifest["versions"][0])
            self.assertFalse(any("top10" in n for n in result.files))

    def test_partial_late_purchases_keep_the_last_complete_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "resg"
            shutil.copytree(FIXTURES, root)
            self.complete_roster(root)
            self.top10(root, NOW_ISO)
            source = fetch.DirSource(root)
            old = fetch.build(source, {}, NOW, {})
            self.assertIn("shopTop10", old.manifest["versions"][0])
            invalid = (
                lambda c: c.pop("5"),
                lambda c: c.update({"4": []}),
                lambda c: c.update({"3": c["2"]}),
                lambda c: c.update({"2": [[3078, [3031, 3085], 9, 5, 5556]]}),
                lambda c: c.update({"2": [[3085, [3031, 3085], 10, 5, 5000]]}),
                lambda c: c.update({"2": [[3085, [3031, 3085], 9, 5, 10000]]}),
            )
            for index, change in enumerate(invalid):
                with self.subTest(case=index):
                    self.top10(root, "2026-12-11T01:00:00Z",
                               lambda doc: change(doc["ia"]["combos"]))
                    with contextlib.redirect_stderr(io.StringIO()):
                        update = fetch.build(source, old.manifest, NOW, self.present_of(old))
                    self.assertEqual(update.manifest["versions"], old.manifest["versions"])
                    self.assertFalse(update.changed)
                    self.assertFalse(update.obsolete)

    def test_invalid_equipment_cannot_replace_good_data(self):
        self.assertTrue(fetch._shop_rows([[3031, 9, 5, 5556]], single=True))
        self.assertFalse(fetch._shop_rows([[3031, 9, 5, 4999]], single=True))
        self.assertFalse(fetch._shop_rows([[3031, [0], 9, 5, 5556]]))
        self.assertFalse(fetch._shop_rows([[3031, [3031], 0, 0, 0]]))
        self.assertFalse(fetch._shop_rows([[3031, [3031], 12, 14, 11667]]))
        self.assertFalse(fetch._shop_rows([[3031, [3031], 9, 5]]))
        self.assertFalse(fetch._shop_rows([]))

    @staticmethod
    def present_of(result):
        return {asset["asset"]: asset["size"] for v in result.manifest["versions"]
                for asset in [v, v.get("shopTop10")] if asset}

    def test_build_rebuilds_versions_missing_or_resized_on_the_release(self):
        first = fetch.build(self.source, {}, NOW, {})
        later = datetime(2026, 12, 11, 2, 7, 0, tzinfo=timezone.utc)
        present = self.present_of(first)
        absent = dict(present)
        del absent["resg-16.23.zip"]
        r = fetch.build(self.source, first.manifest, later, absent)
        self.assertEqual(r.changed, ["resg-16.23.zip"])
        resized = dict(present, **{"resg-16.24.zip": present["resg-16.24.zip"] + 1})
        r = fetch.build(self.source, first.manifest, later, resized)
        self.assertEqual(r.changed, ["resg-16.24.zip"])
        # An empty release (deleted by hand) rebuilds everything the manifest knew.
        r = fetch.build(self.source, first.manifest, later, {})
        self.assertEqual(sorted(r.changed), ["resg-16.23.zip", "resg-16.24.zip"])

    def test_build_repacks_a_version_whose_collected_at_changed(self):
        first = fetch.build(self.source, {}, NOW, {})
        later = datetime(2026, 12, 11, 2, 7, 0, tzinfo=timezone.utc)
        previous = json.loads(json.dumps(first.manifest))
        for v in previous["versions"]:
            if v["version"] == "16.24":
                v["collectedAt"] = "2026-01-01T00:00:00.000Z"
        r = fetch.build(self.source, previous, later, self.present_of(first))
        self.assertEqual(r.changed, ["resg-16.24.zip"])

    def test_read_present_parses_asset_sizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "present.txt"
            self.assertEqual(fetch.read_present(f), {})
            f.write_text("", "utf-8")
            self.assertEqual(fetch.read_present(f), {})
            f.write_text("manifest.json 812\nresg-16.24.zip 1234\n\n", "utf-8")
            self.assertEqual(fetch.read_present(f), {"manifest.json": 812, "resg-16.24.zip": 1234})

    def test_build_lists_404_champions_as_missing(self):
        r = fetch.build(self.source, {}, NOW, {})
        by_version = {v["version"]: v for v in r.manifest["versions"]}
        self.assertEqual(by_version["16.24"]["missing"], [1])
        self.assertEqual(by_version["16.23"]["missing"], [])

    def test_build_aborts_on_invalid_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(FIXTURES, tmp, dirs_exist_ok=True)
            bad = Path(tmp) / "api/v1/versions/16.24/champions/2.js"
            bad.write_text("not a module", "utf-8")
            with self.assertRaises(ValueError):
                fetch.build(fetch.DirSource(tmp), {}, NOW, {})

    def test_build_marks_dropped_versions_obsolete(self):
        previous = {"versions": [
            {"version": "16.22", "collectedAt": "2026-11-01T00:00:00Z", "asset": "resg-16.22.zip",
             "size": 1, "sha256": "x", "missing": []}]}
        r = fetch.build(self.source, previous, NOW, {})
        self.assertEqual(r.obsolete, ["resg-16.22.zip"])

    def test_a_version_seen_for_the_first_time_records_when(self):
        r = fetch.build(self.source, {}, NOW, {})
        self.assertEqual({v["version"]: v["firstSeenAt"] for v in r.manifest["versions"]},
                         {"16.24": NOW_ISO, "16.23": NOW_ISO})
        self.assertEqual(r.new, ["16.24", "16.23"])

    def test_first_seen_is_kept_on_later_runs_also_when_repacked(self):
        first = fetch.build(self.source, {}, NOW, {})
        later = datetime(2026, 12, 11, 2, 7, 0, tzinfo=timezone.utc)
        for present in (self.present_of(first), {}):  # carried forward, then packed again
            r = fetch.build(self.source, first.manifest, later, present)
            self.assertEqual(r.new, [])
            self.assertEqual([v["firstSeenAt"] for v in r.manifest["versions"]], [NOW_ISO, NOW_ISO])

    def test_a_version_known_before_first_seen_was_recorded_counts_from_that_check(self):
        first = fetch.build(self.source, {}, NOW, {})
        previous = json.loads(json.dumps(first.manifest))
        previous["checkedAt"] = "2026-12-09T02:07:00Z"
        for v in previous["versions"]:
            del v["firstSeenAt"]
        later = datetime(2026, 12, 11, 2, 7, 0, tzinfo=timezone.utc)
        r = fetch.build(self.source, previous, later, self.present_of(first))
        self.assertEqual(r.new, [])
        self.assertEqual([v["firstSeenAt"] for v in r.manifest["versions"]],
                         ["2026-12-09T02:07:00Z", "2026-12-09T02:07:00Z"])

    def test_a_new_version_next_to_a_known_one(self):
        previous = {"checkedAt": "2026-12-01T02:07:00Z", "versions": [
            {"version": "16.23", "collectedAt": "2026-11-20T08:00:00Z", "asset": "resg-16.23.zip",
             "size": 1, "sha256": "x", "missing": [], "firstSeenAt": "2026-11-06T02:07:00Z"}]}
        r = fetch.build(self.source, previous, NOW, {"resg-16.23.zip": 1})
        self.assertEqual(r.new, ["16.24"])
        self.assertEqual({v["version"]: v["firstSeenAt"] for v in r.manifest["versions"]},
                         {"16.24": NOW_ISO, "16.23": "2026-11-06T02:07:00Z"})

    def test_manifest_hashes_match_files(self):
        r = fetch.build(self.source, {}, NOW, {})
        for v in r.manifest["versions"]:
            data = r.files[v["asset"]]
            self.assertEqual(v["size"], len(data))
            self.assertEqual(v["sha256"], hashlib.sha256(data).hexdigest())
        vf = r.manifest["versionsFile"]
        self.assertEqual(vf["asset"], "versions.js")
        self.assertEqual(vf["sha256"], hashlib.sha256(r.files["versions.js"]).hexdigest())
        self.assertEqual(vf["size"], len(r.files["versions.js"]))


class MainTests(unittest.TestCase):
    def run_main(self, tmp, previous=None):
        prev = Path(tmp) / "previous.json"
        if previous is not None:
            prev.write_text(json.dumps(previous), "utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = fetch.main(["--out", str(Path(tmp) / "out"), "--previous", str(prev),
                               "--present", str(Path(tmp) / "present.txt"), "--source-dir", str(FIXTURES)])
        self.assertEqual(code, 0)
        return buf.getvalue().splitlines()

    def test_each_run_names_the_listed_versions_and_any_new_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            lines = self.run_main(tmp, {"checkedAt": "2026-12-01T02:07:00Z", "versions": [
                {"version": "16.23", "collectedAt": "2026-11-20T08:00:00Z", "asset": "resg-16.23.zip",
                 "size": 1, "sha256": "x", "missing": [], "firstSeenAt": "2026-11-06T02:07:00Z"}]})
        self.assertIn("resg lists 16.24 (collected 2026-12-05T08:00:00Z), 16.23 (collected 2026-11-20T08:00:00Z)",
                      lines)
        self.assertIn("new version: 16.24", lines)
        self.assertTrue(any(l.startswith("::notice title=New resg version::16.24 first seen ") for l in lines))

    def test_a_run_without_a_new_version_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.run_main(tmp)
            manifest = json.loads((Path(tmp) / "out" / "manifest.json").read_text("utf-8"))
            lines = self.run_main(tmp, manifest)
        self.assertIn("new version: none", lines)
        self.assertFalse(any(l.startswith("::notice") for l in lines))


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class HttpSourceTests(unittest.TestCase):
    def make(self, script):
        self.now = 0.0
        self.sleeps = []
        self.calls = []
        script = list(script)

        def sleep(s):
            self.sleeps.append(s)
            self.now += s

        def opener(req, timeout=None):
            self.calls.append((self.now, req.full_url, req.get_header("User-agent")))
            item = script.pop(0)
            if isinstance(item, Exception):
                raise item
            return FakeResponse(item)

        return fetch.HttpSource("https://example.test/", 1.0, sleep, opener, lambda: self.now)

    def test_http_source_waits_between_requests_and_retries(self):
        err = urllib.error.HTTPError("u", 503, "x", {}, None)
        src = self.make([b"a", b"b", err, err, err, b"ok", err, err, err, err])
        self.assertEqual(src.get("one"), b"a")
        self.assertEqual(src.get("two"), b"b")
        times = [c[0] for c in self.calls]
        self.assertGreaterEqual(times[1] - times[0], 1.0)
        self.assertEqual(self.calls[0][1], "https://example.test/one")
        self.assertEqual(self.calls[0][2], "lobby-buddy-data-mirror/1")
        self.sleeps.clear()
        self.assertEqual(src.get("three"), b"ok")
        self.assertEqual(self.sleeps[-3:], [2, 4, 8])
        times = [c[0] for c in self.calls[2:6]]
        for a, b in zip(times, times[1:]):
            self.assertGreaterEqual(b - a, 1.0)
        self.sleeps.clear()
        with self.assertRaises(fetch.Unavailable):
            src.get("four")
        self.assertEqual([s for s in self.sleeps if s >= 2], [2, 4, 8])
        self.assertEqual(len(self.calls), 10)

    def test_http_source_retries_incomplete_read(self):
        class Broken(FakeResponse):
            def read(self):
                raise http.client.IncompleteRead(b"par")

        src = self.make([b"x", b"y"])
        orig = src.opener
        state = {"n": 0}

        def opener(req, timeout=None):
            state["n"] += 1
            if state["n"] == 1:
                self.calls.append((self.now, req.full_url, None))
                return Broken(b"")
            return orig(req, timeout=timeout)

        src.opener = opener
        self.assertEqual(src.get("p"), b"x")
        self.assertEqual(state["n"], 2)
        self.assertEqual([s for s in self.sleeps if s >= 2], [2])

    def test_http_source_not_found_does_not_retry(self):
        src = self.make([urllib.error.HTTPError("u", 404, "nf", {}, None)])
        with self.assertRaises(fetch.NotFound):
            src.get("missing")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.sleeps, [])


if __name__ == "__main__":
    unittest.main()
