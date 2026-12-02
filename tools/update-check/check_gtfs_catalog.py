#!/usr/bin/env python3
"""GTFSカタログ（gtfs-data.jp）の差分検知。

使い方:
  python3 check_gtfs_catalog.py --snapshot state/gtfs_catalog_snapshot.json

- カタログAPIから全フィードを取得し、正規化して前回スナップショットと比較する。
- 差分があれば GitHub Issues へ起票（または既存Issueへコメント）し、
  起票が成功した場合にだけスナップショットを更新する。
- 差分ゼロ・初回（スナップショット生成のみ）の場合は Issue を作らない。
- 依存は Python 標準ライブラリと gh CLI のみ。

終了コード: 0=正常（差分なし／起票完了／初期登録）, 1=異常（取得失敗・起票失敗など）
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone, timedelta

CATALOG_URL = "https://api.gtfs-data.jp/v2/feeds"
JST = timezone(timedelta(hours=9))

# 差分判定に使う項目（この順でスナップショットにも保存する）
TRACKED_FIELDS = [
    "organization_id", "organization_name", "feed_id", "feed_name",
    "feed_license", "feed_license_url",
    "feed_is_discontinued", "feed_discontinued_date",
    "last_updated_at", "last_published_at",
    "latest_feed_start_date", "latest_feed_end_date",
]
LICENSE_FIELDS = ["feed_license", "feed_license_url"]
UPDATE_FIELDS = ["last_updated_at", "last_published_at",
                 "latest_feed_start_date", "latest_feed_end_date"]
NAME_FIELDS = ["organization_name", "feed_name"]

TITLE_PREFIX_NORMAL = "[自動検知] GTFSカタログの更新"
TITLE_PREFIX_LICENSE = "[自動検知・要確認] GTFSライセンス表記の変更"


def fetch_catalog():
    req = urllib.request.Request(CATALOG_URL, headers={"User-Agent": "stat-map-data-check/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.load(resp)
    body = data.get("body")
    if not isinstance(body, list):
        raise ValueError("カタログAPIの応答形式が想定と違います（body が配列ではありません）")
    return body


def normalize(feeds):
    out = {}
    for f in feeds:
        key = f"{f.get('organization_id', '')}/{f.get('feed_id', '')}"
        rec = {k: f.get(k, "" if k not in ("feed_is_discontinued",) else False) for k in TRACKED_FIELDS}
        out[key] = rec
    return out


def is_cc_family(license_text):
    """公開可と確認済みの範囲（CC BY 系・CC0）かどうか。
    NC（非商用）や ND（改変禁止）を含む表記は、部分一致で安全側に
    誤判定しないよう範囲外として警告する。"""
    t = (license_text or "").upper().strip()
    if not t or "NC" in t or "ND" in t:
        return False
    return "CC BY" in t or "CC0" in t or t == "CC-BY"


def diff_snapshots(old, new):
    d = {"license": [], "added": [], "removed": [], "discontinued": [],
         "updated": [], "renamed": []}
    for key in sorted(new):
        if key not in old:
            d["added"].append((key, new[key]))
    for key in sorted(old):
        if key not in new:
            d["removed"].append((key, old[key]))
    for key in sorted(set(old) & set(new)):
        o, n = old[key], new[key]
        lic_changes = [(f, o.get(f, ""), n.get(f, "")) for f in LICENSE_FIELDS
                       if str(o.get(f, "")) != str(n.get(f, ""))]
        if lic_changes:
            d["license"].append((key, n, lic_changes))
            continue  # ライセンス変更は最優先で分類し、他分類と重ねない
        if not o.get("feed_is_discontinued") and n.get("feed_is_discontinued"):
            d["discontinued"].append((key, n))
            continue
        upd = [(f, o.get(f, ""), n.get(f, "")) for f in UPDATE_FIELDS
               if str(o.get(f, "")) != str(n.get(f, ""))]
        if upd:
            d["updated"].append((key, n, upd))
            continue
        ren = [(f, o.get(f, ""), n.get(f, "")) for f in NAME_FIELDS
               if str(o.get(f, "")) != str(n.get(f, ""))]
        if ren:
            d["renamed"].append((key, n, ren))
    return d


def has_diff(d):
    return any(d[k] for k in d)


def find_open_issue(title_prefix, label):
    """同じラベル＋件名プレフィックスの open な Issue があればその番号を返す。"""
    r = subprocess.run(
        ["gh", "issue", "list", "--label", label, "--state", "open",
         "--limit", "100", "--json", "number,title"],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"gh issue list に失敗: {r.stderr.strip()}")
    for issue in json.loads(r.stdout or "[]"):
        if issue["title"].startswith(title_prefix):
            return issue["number"]
    return None


def post_issue(title_prefix, title, body, labels):
    """既存Issueがあればコメント、なければ新規作成。"""
    existing = find_open_issue(title_prefix, labels[0])
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as tf:
        tf.write(body)
        path = tf.name
    try:
        if existing:
            r = subprocess.run(["gh", "issue", "comment", str(existing),
                                "--body-file", path],
                               capture_output=True, text=True)
            action = f"既存Issue #{existing} へコメント"
        else:
            cmd = ["gh", "issue", "create", "--title", title, "--body-file", path]
            for lab in labels:
                cmd += ["--label", lab]
            r = subprocess.run(cmd, capture_output=True, text=True)
            action = "Issueを新規作成"
        if r.returncode != 0:
            raise RuntimeError(f"gh による起票に失敗: {r.stderr.strip()}")
        print(f"{action}: {title}")
    finally:
        os.unlink(path)


def md_table(rows, header):
    lines = ["| " + " | ".join(header) + " |",
             "|" + "|".join("---" for _ in header) + "|"]
    for r in rows:
        lines.append("| " + " | ".join(str(c).replace("|", "｜") for c in r) + " |")
    return "\n".join(lines)


def build_normal_body(d, date_str, now_jst):
    parts = [f"GTFSカタログ（gtfs-data.jp）の自動検知です。検知日時：{now_jst}（JST）",
             "これは自動検知です。データの再取得やアプリへの反映は、人の判断で行ってください。", ""]
    if d["added"]:
        parts += ["## 新規フィード", md_table(
            [(k, v["organization_name"], v["feed_name"], v["feed_license"]) for k, v in d["added"]],
            ["キー", "事業者", "フィード", "ライセンス"]), ""]
    if d["discontinued"]:
        parts += ["## 提供終了になったフィード", md_table(
            [(k, v["organization_name"], v["feed_name"], v.get("feed_discontinued_date", ""))
             for k, v in d["discontinued"]],
            ["キー", "事業者", "フィード", "終了日"]), ""]
    if d["removed"]:
        parts += ["## カタログから消えたフィード", md_table(
            [(k, v["organization_name"], v["feed_name"]) for k, v in d["removed"]],
            ["キー", "事業者", "フィード"]), ""]
    if d["updated"]:
        rows = []
        for k, v, changes in d["updated"]:
            rows.append((k, v["organization_name"], v["feed_name"],
                         "、".join(f"{f}: {a} → {b}" for f, a, b in changes)))
        parts += ["## データが更新されたフィード", md_table(
            rows, ["キー", "事業者", "フィード", "変化"]), ""]
    if d["renamed"]:
        rows = []
        for k, v, changes in d["renamed"]:
            rows.append((k, "、".join(f"{f}: {a} → {b}" for f, a, b in changes)))
        parts += ["## 軽微な変更（名称）", md_table(rows, ["キー", "変化"]), ""]
    parts.append(f"出典：{CATALOG_URL}")
    return "\n".join(parts)


def build_license_body(d, now_jst):
    parts = ["GTFSカタログの **ライセンス表記の変更** を検知しました。検知日時：" + now_jst + "（JST）",
             "ライセンスは公開可否に直結します。次回の公開用反映の前に、データ台帳で該当フィードの扱いを確認してください。",
             "これは自動検知です。反映の判断は人が行ってください。", ""]
    rows = []
    for key, v, changes in d["license"]:
        desc = "、".join(f"{f}: 「{a}」→「{b}」" for f, a, b in changes)
        new_lic = v.get("feed_license", "")
        scope = "CC系の範囲内" if is_cc_family(new_lic) else "**⚠ CC系の範囲外（要確認）**"
        rows.append((key, v["organization_name"], v["feed_name"], desc, scope))
    parts += [md_table(rows, ["キー", "事業者", "フィード", "変更", "判定"]), "",
              f"出典：{CATALOG_URL}"]
    return "\n".join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", required=True)
    args = ap.parse_args()

    if os.environ.get("DATA_CHECK_ENABLED", "true").lower() == "false":
        print("DATA_CHECK_ENABLED=false のためスキップします。")
        return 0

    feeds = fetch_catalog()
    current = normalize(feeds)
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_jst = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    date_str = datetime.now(JST).strftime("%Y-%m-%d")

    snapshot = {
        "format_version": 1,
        "source": CATALOG_URL,
        "taken_at": now_utc,
        "feed_count": len(current),
        "feeds": {k: current[k] for k in sorted(current)},
    }

    if not os.path.exists(args.snapshot):
        os.makedirs(os.path.dirname(args.snapshot) or ".", exist_ok=True)
        with open(args.snapshot, "w", encoding="utf-8") as fh:
            json.dump(snapshot, fh, ensure_ascii=False, indent=1, sort_keys=True)
        print(f"初回：スナップショットを作成しました（{len(current)}件）。Issueは作りません。")
        return 0

    with open(args.snapshot, encoding="utf-8") as fh:
        old = json.load(fh).get("feeds", {})

    d = diff_snapshots(old, current)
    if not has_diff(d):
        print("差分はありませんでした。")
        return 0

    print(f"差分を検知：ライセンス{len(d['license'])} 新規{len(d['added'])} "
          f"終了{len(d['discontinued'])} 削除{len(d['removed'])} "
          f"更新{len(d['updated'])} 名称{len(d['renamed'])}")

    # 起票を先に行い、成功した場合にだけスナップショットを前進させる
    if d["license"]:
        title = f"{TITLE_PREFIX_LICENSE}（{len(d['license'])}件）{date_str}"
        post_issue(TITLE_PREFIX_LICENSE, title,
                   build_license_body(d, now_jst), ["data-check", "license-change"])
    if any(d[k] for k in ("added", "removed", "discontinued", "updated", "renamed")):
        title = (f"{TITLE_PREFIX_NORMAL}（新規{len(d['added'])}／更新{len(d['updated'])}／"
                 f"終了{len(d['discontinued'])}／削除{len(d['removed'])}）{date_str}")
        post_issue(TITLE_PREFIX_NORMAL, title,
                   build_normal_body(d, date_str, now_jst), ["data-check"])

    with open(args.snapshot, "w", encoding="utf-8") as fh:
        json.dump(snapshot, fh, ensure_ascii=False, indent=1, sort_keys=True)
    print("スナップショットを更新しました。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # 失敗は失敗として終わる（スナップショットは前進しない）
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
