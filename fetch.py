"""Mirror resg.top statistics for the newest two game versions into release assets."""
import argparse
import hashlib
import http.client
import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path

BASE_URL = "https://cdn.resg.top/"
USER_AGENT = "lobby-buddy-data-mirror/1"
KEEP_VERSIONS = 2
RETRY_WAITS = (2, 4, 8)
PREFIX = "export default"
VERSION_RE = re.compile(r"^[0-9A-Za-z._-]+$")
ZIP_TIME = (1980, 1, 1, 0, 0, 0)

# new: kept versions this run sees for the first time; listing: resg's versions, newest first.
Result = namedtuple("Result", "manifest files obsolete changed new listing")


class NotFound(Exception):
    pass


class Unavailable(Exception):
    pass


def parse_module(text):
    """Parse `export default <json>;` like the app's ResgModule.Parse."""
    t = text.strip()
    if not t.startswith(PREFIX):
        raise ValueError("expected a module starting with 'export default'")
    t = t[len(PREFIX):].strip()
    if t.endswith(";"):
        t = t[:-1].rstrip()
    try:
        value = json.loads(t)
    except json.JSONDecodeError as e:
        raise ValueError("module value is not valid JSON") from e
    if value is None:
        raise ValueError("module value is null")
    return value


class DirSource:
    def __init__(self, root):
        self.root = Path(root)

    def get(self, path):
        p = self.root / path
        if not p.is_file():
            raise NotFound(path)
        return p.read_bytes()


class HttpSource:
    def __init__(self, base_url, min_interval=1.0, sleep=time.sleep,
                 opener=urllib.request.urlopen, clock=time.monotonic):
        self.base_url = base_url
        self.min_interval = min_interval
        self.sleep = sleep
        self.opener = opener
        self.clock = clock
        self._last = None

    def _pace(self):
        if self._last is not None:
            wait = self.min_interval - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
        self._last = self.clock()

    def get(self, path):
        url = self.base_url + path
        attempts = len(RETRY_WAITS) + 1
        for attempt in range(attempts):
            if attempt:
                self.sleep(RETRY_WAITS[attempt - 1])
            self._pace()
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with self.opener(req, timeout=60) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise NotFound(path) from e
                last = e
            except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
                last = e
        raise Unavailable(f"{path}: {last}") from last


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _iso(now):
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _time_key(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        raise ValueError(f"bad collectedAt: {value!r}")


def _fetch_module(source, path):
    data = source.get(path)
    parse_module(data.decode("utf-8"))
    return data


def _pack(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, entries[name], compresslevel=9)
    return buf.getvalue()


def _fetch_version(source, version):
    root = f"api/v1/versions/{version}/"
    entries = {}
    champs = _fetch_module(source, root + "champions.js")
    entries[root + "champions.js"] = champs
    entries[root + "augments.js"] = _fetch_module(source, root + "augments.js")
    items = parse_module(champs.decode("utf-8")).get("items")
    if not isinstance(items, list):
        raise ValueError(f"{version}: champions.js has no items list")
    missing = []
    for item in items:
        cid = item.get("id") if isinstance(item, dict) else None
        if not isinstance(cid, int) or isinstance(cid, bool):
            raise ValueError(f"{version}: champion without integer id")
        for suffix in (".js", ".ac.js"):
            path = f"{root}champions/{cid}{suffix}"
            try:
                entries[path] = _fetch_module(source, path)
            except NotFound:
                if cid not in missing:
                    missing.append(cid)
    return entries, sorted(missing)


def build(source, previous, now, present):
    """present maps the release's asset names to their sizes; an entry of the previous
    manifest is carried forward only when its asset is there with the same size.

    Each kept version carries firstSeenAt, the first run that found it at resg: now for a version
    the previous manifest lacks, else the previous value (or, from a manifest written before
    firstSeenAt existed, its checkedAt: the version was seen no later than that)."""
    versions_bytes = source.get("api/v1/versions.js")
    listing = parse_module(versions_bytes.decode("utf-8"))
    if not isinstance(listing, list):
        raise ValueError("versions.js is not a list")
    for v in listing:
        if not isinstance(v, dict) or not VERSION_RE.match(str(v.get("version", ""))):
            raise ValueError("versions.js has an invalid version entry")
    ordered = sorted(listing, key=lambda v: _time_key(v["collectedAt"]), reverse=True)
    newest = ordered[:KEEP_VERSIONS]

    old = {e["version"]: e for e in (previous or {}).get("versions", [])}
    known_since = (previous or {}).get("checkedAt") or _iso(now)
    files = {"versions.js": versions_bytes}
    entries_out, changed, new = [], [], []
    for v in newest:
        name, collected = v["version"], v["collectedAt"]
        prev = old.get(name)
        if prev is None:
            new.append(name)
        first_seen = (prev.get("firstSeenAt") or known_since) if prev else _iso(now)
        if (prev and prev.get("collectedAt") == collected
                and present.get(prev.get("asset")) == prev.get("size")):
            entries_out.append(dict(prev, firstSeenAt=first_seen))
            continue
        entries, missing = _fetch_version(source, name)
        data = _pack(entries)
        asset = f"resg-{name}.zip"
        files[asset] = data
        changed.append(asset)
        entries_out.append({"version": name, "collectedAt": collected, "asset": asset,
                            "size": len(data), "sha256": _sha256(data), "missing": missing,
                            "firstSeenAt": first_seen})

    kept = {e["asset"] for e in entries_out}
    obsolete = sorted(e["asset"] for e in old.values() if e["asset"] not in kept)
    manifest = {
        "schema": 1,
        "checkedAt": _iso(now),
        "source": BASE_URL,
        "versionsFile": {"asset": "versions.js", "size": len(versions_bytes),
                         "sha256": _sha256(versions_bytes)},
        "versions": entries_out,
    }
    return Result(manifest, files, obsolete, changed, new, ordered)


def read_present(path):
    """Reads lines of "<asset name> <size>"; a missing or empty file means nothing is on the release."""
    present = {}
    p = Path(path)
    if not p.is_file():
        return present
    for line in p.read_text("utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            present[parts[0]] = int(parts[1])
    return present


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--previous", required=True)
    ap.add_argument("--present", required=True,
                    help="file with one '<asset> <size>' line per asset on the release")
    ap.add_argument("--source-dir")
    args = ap.parse_args(argv)

    prev_path = Path(args.previous)
    previous = json.loads(prev_path.read_text("utf-8")) if prev_path.is_file() else {}
    source = DirSource(args.source_dir) if args.source_dir else HttpSource(BASE_URL)
    result = build(source, previous, datetime.now(timezone.utc), read_present(args.present))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in result.files.items():
        (out / name).write_bytes(data)
    (out / "manifest.json").write_text(json.dumps(result.manifest, indent=2) + "\n", "utf-8")
    (out / "obsolete.txt").write_text("".join(n + "\n" for n in result.obsolete), "utf-8")
    print(f"checked {result.manifest['checkedAt']}: {len(result.changed)} changed "
          f"({', '.join(result.changed) or 'none'}), {len(result.obsolete)} obsolete")
    print("resg lists " + ", ".join(f"{v['version']} (collected {v['collectedAt']})" for v in result.listing))
    print(f"new version: {', '.join(result.new) or 'none'}")
    seen = {v["version"]: v["firstSeenAt"] for v in result.manifest["versions"]}
    for name in result.new:
        # An annotation on the workflow run's page.
        print(f"::notice title=New resg version::{name} first seen {seen[name]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
