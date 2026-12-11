"""Checks a copy of the Lobby Buddy plugin's champion win-rate table before it is published.

The daily job copies winrates.json unchanged from the plugin repository's data branch
(XuehangXu0907/lobby-buddy, published there each day from Hexdata) and uploads it as a
release asset next to the resg mirror. This check keeps a broken or truncated copy from
replacing the last good asset: the file must be a JSON object whose "champions" object has
at least 100 entries keyed by a positive champion id, each with numeric "win" and "pick"
percentages from 0 to 100. The bytes themselves are never changed.

Usage: python winrates.py <path>   (exit code 0 when the file may be published)
"""

import json
import sys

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


def main(argv):
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    with open(argv[1], "rb") as file:
        reason = check(file.read())
    if reason:
        print(f"winrates.json not published: {reason}", file=sys.stderr)
        return 1
    print("winrates.json ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
