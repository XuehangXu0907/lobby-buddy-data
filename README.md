# lobby-buddy-data

An unofficial mirror of the public ARAM Mayhem statistics published by
[resg.top](https://resg.top/), made for the Lobby Buddy app.

The data belongs to resg.top. The mirrored files are copied unchanged, byte for
byte; nothing in them is edited or merged. The one derived file is
`winrates.json` (see below). This repository is not affiliated
with resg.top. If you want the statistics for your own use, please go to the
source.

A scheduled GitHub Actions job runs every day at 10:07 Beijing time (02:07 UTC)
and can also be started by hand. It asks resg.top for at most one file per
second, keeps the newest two game versions (by `collectedAt`), packs each into a
zip, and publishes the zips as release assets.

## Release layout

The original champion and augment archives remain unchanged. ResG's
site-wide top 10% equipment data has a separate archive for each supported
patch. The optional `versions[].shopTop10` object includes `skillBand`,
`version`, `generatedAt`, `champions`, `asset`, `size` and `sha256`.

The daily run checks skill metadata even when the regular collection did
not change. Before it publishes the filtered archive, it verifies the roster,
skill band, generation time, sample counts and equipment rows for every
champion. It checks all five purchase stages, including each path's length,
final item and sample bound. If any file is missing or inconsistent, the
last complete cohort remains available. Regular updates and `winrates.json` are independent of
the filtered cohort. Consumers should validate the asset size and SHA-256
before replacing their local data.

Everything lives in the release tagged `data`:

    https://github.com/XuehangXu0907/lobby-buddy-data/releases/download/data/<asset>

| Asset | Content |
| --- | --- |
| `manifest.json` | Index of the mirror (see below). |
| `versions.js` | resg's `api/v1/versions.js`, unchanged. |
| `resg-<version>.zip` | Original hero and augment modules for the newest two versions. |
| `resg-<version>-top10-<hash>.zip` | Optional global top 10% archive. The file name contains the first 16 characters of its SHA-256. |
| `winrates.json` | Champion win and pick rates computed from the mirror, for Lobby Buddy (see below). |

Zip entries use resg's own paths, so `https://cdn.resg.top/<entry>` is the
original of each file:

- `api/v1/versions/<version>/champions.js`
- `api/v1/versions/<version>/augments.js`
- `api/v1/versions/<version>/champions/<id>.js`
- `api/v1/versions/<version>/champions/<id>.ac.js`
- `api/v1/skill/<version>/meta.js` when the top 10% cohort is complete
- `api/v1/skill/<version>/top10/champions.js` and `champions/<id>.js` for that cohort

A champion file that resg answers with 404 is skipped and its id is listed in
`missing`.

`manifest.json`:

    {
      "schema": 1,
      "checkedAt": "2026-12-10T02:07:31Z",
      "source": "https://cdn.resg.top/",
      "versionsFile": {"asset": "versions.js", "size": 0, "sha256": "..."},
      "versions": [
        {"version": "16.24", "collectedAt": "...", "asset": "resg-16.24.zip",
         "size": 0, "sha256": "...", "missing": [], "firstSeenAt": "2026-12-10T02:07:31Z"}
      ]
    }

`sha256` is lowercase hex. `firstSeenAt` is the run that first found the version at resg and
stays the same on later runs (a version already mirrored before the field existed gets the
previous run's `checkedAt`). Every run reads resg's version list and logs it, for example
`resg lists 16.24 (collected ...), 16.23 (collected ...)` and `new version: none`; a version seen
for the first time is also shown as a "New resg version" notice on the workflow run's page.
`checkedAt` changes on every run, so the job commits
`manifest.json` daily; that also keeps the scheduled workflow from being paused
for inactivity. A mirror is fresh while `checkedAt` is at most 3 days old.

`winrates.json` holds the champion win and pick rates that the
[Lobby Buddy plugin](https://github.com/XuehangXu0907/lobby-buddy) and the Lobby Buddy app show
in ARAM Mayhem champion select (数据来源：resg.top). After the zips are uploaded, the daily job
runs `winrates.py`, which reads `champions.js` from the zip of the newest mirrored version from
its 7th day on (before that, the version before it; a version counts as begun at the earlier of
the previous one's last collection and its own `firstSeenAt`), after checking the zip against
`manifest.json`'s `sha256`:

    {
      "source": "resg.top", "credit": "数据来源：resg.top", "url": "https://resg.top/",
      "patch": "16.24", "date": "2026-12-11", "collectedAt": "2026-12-11T10:31:50.080Z",
      "games": 670827, "note": "...",
      "champions": {"157": {"win": 59.3, "pick": 11.8}}
    }

`win` is wins / games (resg's `wm` / `tm`) and `pick` the share of games the champion was in
(`tm` / (all `tm` / 10), ten champions a game), both in percent with one decimal. `date` is
`collectedAt` in Beijing time. Champions under 1,000 games are left out. With fewer than 150
champions, or a zip that is missing or differs from the manifest, nothing is uploaded and the
last good asset stays. (Until 2026-12-11 this file was a copy of a Hexdata table.)

If the `data` release is deleted or an asset is removed or replaced by hand, the
next run notices: before fetching, the job lists the release's assets with their
sizes and carries a version forward from the committed `manifest.json` only when
its zip is on the release with the same size. Anything missing or different is
packed again from resg.top.

GitHub disables a scheduled workflow after 60 days without activity in a
repository. The daily `manifest.json` commit counts as activity, but if the
schedule is ever paused, re-enable it under Actions, then the `daily` workflow,
then Enable.

## Development

    python -m unittest discover -s tests -v
    python fetch.py --out out --previous manifest.json --present present.txt --source-dir tests/fixtures/resg
    python winrates.py --manifest out/manifest.json --zips out --out out/winrates.json

The fixtures are small synthetic files shaped like resg's modules; they contain
no real resg data. The tests never use the network.

## 说明

这是 resg.top 公开统计数据的非官方镜像,仅供 Lobby Buddy 应用使用。数据版权归
resg.top 所有,文件原样复制,未做任何修改。每天北京时间 10:07 自动更新。
`winrates.json` 是从镜像算出的英雄胜率和选取率（数据来源：resg.top）,供 Lobby Buddy 插件和应用
在海克斯大乱斗选英雄时显示;这是唯一一份经过计算的文件。新版本从第 7 天起才使用,之前用上一个版本;
第 1 天取上一个版本最后一次采集和镜像第一次发现新版本(`firstSeenAt`)中较早的时间。每次运行都会在日志里
列出 resg 当前的版本,发现新版本时在运行页面上显示提示。
