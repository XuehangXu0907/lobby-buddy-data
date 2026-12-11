# lobby-buddy-data

An unofficial mirror of the public ARAM Mayhem statistics published by
[resg.top](https://resg.top/), made for the Lobby Buddy app.

The data belongs to resg.top. The files are copied unchanged, byte for byte;
nothing is edited, merged or recomputed here. This repository is not affiliated
with resg.top. If you want the statistics for your own use, please go to the
source.

A scheduled GitHub Actions job runs every day at 10:07 Beijing time (02:07 UTC)
and can also be started by hand. It asks resg.top for at most one file per
second, keeps the newest two game versions (by `collectedAt`), packs each into a
zip, and publishes the zips as release assets.

## Release layout

Everything lives in the release tagged `data`:

    https://github.com/XuehangXu0907/lobby-buddy-data/releases/download/data/<asset>

| Asset | Content |
| --- | --- |
| `manifest.json` | Index of the mirror (see below). |
| `versions.js` | resg's `api/v1/versions.js`, unchanged. |
| `resg-<version>.zip` | One zip per version, for the newest two. |
| `winrates.json` | The Lobby Buddy plugin's champion win-rate table (see below). |

Zip entries use resg's own paths, so `https://cdn.resg.top/<entry>` is the
original of each file:

- `api/v1/versions/<version>/champions.js`
- `api/v1/versions/<version>/augments.js`
- `api/v1/versions/<version>/champions/<id>.js`
- `api/v1/versions/<version>/champions/<id>.ac.js`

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
         "size": 0, "sha256": "...", "missing": []}
      ]
    }

`sha256` is lowercase hex. `checkedAt` changes on every run, so the job commits
`manifest.json` daily; that also keeps the scheduled workflow from being paused
for inactivity. A mirror is fresh while `checkedAt` is at most 3 days old.

`winrates.json` is not resg data: it is the champion win and pick rate table that the
[Lobby Buddy plugin](https://github.com/XuehangXu0907/lobby-buddy) publishes each day from
[Hexdata](https://hexdata.com.cn) on its `data` branch (数据来源：Hexdata（hexdata.com.cn）). The
daily job copies it unchanged after `winrates.py` checks it (a JSON table of at least 100
champions); a copy that fails the check or cannot be read leaves the last good asset in place.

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

The fixtures are small synthetic files shaped like resg's modules; they contain
no real resg data. The tests never use the network.

## 说明

这是 resg.top 公开统计数据的非官方镜像,仅供 Lobby Buddy 应用使用。数据版权归
resg.top 所有,文件原样复制,未做任何修改。每天北京时间 10:07 自动更新。
`winrates.json` 是 Lobby Buddy 插件每天从 Hexdata 生成的英雄胜率表,数据来源：Hexdata（hexdata.com.cn）,
同样原样复制。
