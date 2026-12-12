"""Builds the champion win-rate table (winrates.json) from this mirror's resg.top data.

The Lobby Buddy plugin and app show these numbers in ARAM Mayhem champion select. The daily
job runs this after the zips are on the release: it reads champions.js of the newest mirrored
version from its 7th day on (before that, the version before it), from that version's
resg-<version>.zip, after checking the zip against the manifest's sha256. A version counts as
begun at the earlier of the previous version's last collection (that one stops growing when
the patch changes) and the mirror run that first found it (its firstSeenAt); "now" is the
manifest's checkedAt. Per champion:

- win: wins / games (resg's `wm` / `tm`), in percent with one decimal, rounded half up;
- pick: the share of games the champion was in (`tm` / (all `tm` / 10), ten champions a game),
  likewise.

A champion with fewer than 1,000 games is left out (it still counts in the games). Fewer than
150 champions, a missing or changed zip, or a file that fails `check` writes nothing, so the
release keeps its last good winrates.json.

Usage: python winrates.py --manifest out/manifest.json --zips out --out out/winrates.json
"""

import argparse
import hashlib
import io
import json
import math
import os
import sys
import zipfile
from datetime import timedelta, timezone
from pathlib import Path

from fetch import _time_key, parse_module

SOURCE = "resg.top"
CREDIT = "数据来源：resg.top"
URL = "https://resg.top/"
# The user's rule (2026-12-11): a new version is used from its 7th day, six days after it began.
NEW_VERSION_WAIT = timedelta(days=6)
MIN_CHAMPION_GAMES = 1_000
MIN_BUILD_CHAMPIONS = 150
BEIJING = timezone(timedelta(hours=8))

# What the plugin and the app accept (the gate before upload).
MIN_CHAMPIONS = 100
MAX_BYTES = 1024 * 1024


def usable_champions(table):
    """The number of entries the Lobby Buddy app would use."""
    champions = table.get("champions") if isinstance(table, dict) else None
    if not isinstance(champions, dict):
        return 0
    count = 0
    for key, entry in champions.items():
        if not key.isdigit() or int(key) <= 0 or not isinstance(entry, dict):
            continue
        if all(_percent(entry.get(field)) for field in ("win", "pick")):
            count += 1
    return count


def _percent(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100


def check(data):
    """None when the bytes may be published, else the reason they may not."""
    if len(data) > MAX_BYTES:
        return f"larger than {MAX_BYTES} bytes"
    try:
        table = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        return f"not JSON ({error.__class__.__name__})"
    count = usable_champions(table)
    if count < MIN_CHAMPIONS:
        return f"only {count} usable champions"
    return None


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _tenth(value):
    """value / 10 rounded half up to one decimal, for value in tenths of a percent."""
    return math.floor(value + 0.5) / 10


def rates(items):
    """({champion id: {"win", "pick"}}, games) from resg's champion items."""
    valid = [i for i in items if isinstance(i, dict) and _count(i.get("tm")) and _count(i.get("wm"))
             and isinstance(i.get("id"), int) and not isinstance(i.get("id"), bool) and i["id"] > 0
             and i["wm"] <= i["tm"]]
    total = sum(i["tm"] for i in valid)
    games = total / 10
    champions = {}
    for i in valid:
        if i["tm"] < MIN_CHAMPION_GAMES:
            continue
        champions[str(i["id"])] = {"win": _tenth(1000 * i["wm"] / i["tm"]),
                                   "pick": _tenth(10000 * i["tm"] / total)}
    return champions, games


def _items(version, data):
    path = f"api/v1/versions/{version}/champions.js"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        module = parse_module(z.read(path).decode("utf-8"))
    found = module.get("items") if isinstance(module, dict) else None
    if not isinstance(found, list):
        raise ValueError(f"{path} has no items list")
    return found


def choose(manifest):
    """The manifest entry in use at its checkedAt: the newest version from its 7th day on, else
    the one before it. Raises KeyError without checkedAt, ValueError without versions."""
    now = _time_key(manifest["checkedAt"])
    versions = sorted(manifest.get("versions", []), key=lambda v: _time_key(v["collectedAt"]), reverse=True)
    if not versions:
        raise ValueError("no mirrored version")
    if len(versions) == 1:
        return versions[0]
    began = _time_key(versions[1]["collectedAt"])
    if versions[0].get("firstSeenAt"):
        began = min(began, _time_key(versions[0]["firstSeenAt"]))
    return versions[0] if now >= began + NEW_VERSION_WAIT else versions[1]


def build(manifest, read_zip):
    """The table from the version in use (see choose); read_zip(asset) gives a zip's bytes or
    None. Raises ValueError (KeyError without checkedAt) when nothing may be published."""
    entry = choose(manifest)
    version, asset = entry["version"], entry["asset"]
    data = read_zip(asset)
    if data is None:
        raise ValueError(f"{asset} is not there")
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError(f"{asset} does not match the manifest's sha256")
    champions, games = rates(_items(version, data))
    if len(champions) < MIN_BUILD_CHAMPIONS:
        raise ValueError(f"{version}: only {len(champions)} champions with {MIN_CHAMPION_GAMES} games")
    collected = entry["collectedAt"]
    return {
        "source": SOURCE,
        "credit": CREDIT,
        "url": URL,
        "patch": version,
        "date": _time_key(collected).astimezone(BEIJING).strftime("%Y-%m-%d"),
        "collectedAt": collected,
        "games": round(games),
        "note": (f"ARAM Mayhem win and pick rates computed from resg.top's champion table for patch {version} "
                 f"(api/v1/versions/{version}/champions.js in {asset} on this release). Pick rate is the share "
                 f"of games a champion was in; champions under {MIN_CHAMPION_GAMES} games are left out."),
        "champions": champions,
    }


def format_data(data):
    """UTF-8 JSON bytes: one line per field and per champion, as the plugin's file always was."""
    head = [f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}," for k, v in data.items() if k != "champions"]
    rows = [f"    {json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in data["champions"].items()]
    return ("{\n" + "\n".join(head) + '\n  "champions": {\n' + ",\n".join(rows) + "\n  }\n}\n").encode("utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build winrates.json from the mirror's resg zips.")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--zips", required=True, help="folder holding the manifest's resg-<version>.zip files")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    folder = Path(args.zips)

    def read_zip(asset):
        path = folder / asset
        return path.read_bytes() if path.is_file() else None

    try:
        manifest = json.loads(Path(args.manifest).read_text("utf-8"))
        data = build(manifest, read_zip)
        text = format_data(data)
        reason = check(text)
        if reason:
            raise ValueError(reason)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print(f"winrates.json not built: {error}", file=sys.stderr)
        return 1
    tmp = Path(args.out + ".tmp")
    tmp.write_bytes(text)
    os.replace(tmp, args.out)
    print(f"winrates.json: patch {data['patch']}, {len(data['champions'])} champions, "
          f"{data['games']} games, collected {data['collectedAt']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
