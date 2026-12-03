#!/usr/bin/env python3
"""e-Stat 収録統計の更新チェック（getStatsList の差分検知）。

使い方:
  ESTAT_APP_ID=<secret> python3 check_estat.py \
      --watchlist tools/update-check/estat_watchlist.json \
      --snapshot state/estat_stats_snapshot.json

- アプリケーションIDは環境変数 ESTAT_APP_ID（GitHub Secrets）からのみ読む。
  未設定の場合は「未設定」として正常終了（スキップ）する。
- 検知: (1) 監視表の open_date / survey_date の変化
        (2) watchlist のキーワードを含む新しい statsDataId の出現
        (3) 地域メッシュ統計（searchKind=2）への表の出現
- 差分があれば Issue 起票（または既存Issueへコメント）し、成功時にだけ
  スナップショットを前進させる。初回はスナップショット生成のみ。
- 依存は Python 標準ライブラリと gh CLI のみ。

終了コード: 0=正常（差分なし／起票完了／初期登録／ID未設定でスキップ）, 1=異常
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

API_BASE = "https://api.e-stat.go.jp/rest/3.0/app/json/getStatsList"
JST = timezone(timedelta(hours=9))
TITLE_PREFIX = "[自動検知] e-Stat 収録統計の更新"


def api_get(app_id, params):
    qs = urllib.parse.urlencode({"appId": app_id, **params})
    req = urllib.request.Request(f"{API_BASE}?{qs}",
                                 headers={"User-Agent": "stat-map-data-check/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.load(resp)
    result = data.get("GET_STATS_LIST", {}).get("RESULT", {})
    if result.get("STATUS") not in (0, "0"):
        raise ValueError(f"e-Stat API がエラーを返しました: {result.get('ERROR_MSG', result)}")
    return data


def extract_tables(data):
    """getStatsList の応答から {statsDataId: {...}} を作る。単数形(dict)にも対応。"""
    node = (data.get("GET_STATS_LIST", {}).get("STATISTICAL_DATA", {})
            .get("DATA_INF_LIST", {}).get("DATA_INF", []))
    if isinstance(node, dict):
        node = [node]
    tables = {}
    for t in node:
        tid = t.get("@id", "")
        if not tid:
            continue
        stat_name = t.get("STAT_NAME", {})
        tables[tid] = {
            "stats_code": stat_name.get("@code", "") if isinstance(stat_name, dict) else "",
            "title": t.get("TITLE", ""),
            "survey_date": str(t.get("SURVEY_DATE", "")),
            "open_date": str(t.get("OPEN_DATE", "")),
            "cycle": str(t.get("CYCLE", "")),
        }
    return tables


def list_tables(app_id, stats_code, search_kind=None):
    params = {"statsCode": stats_code, "limit": 1000}
    if search_kind:
        params["searchKind"] = search_kind
    return extract_tables(api_get(app_id, params))


def find_open_issue(title_prefix, label):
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


def post_issue(title, body):
    existing = find_open_issue(TITLE_PREFIX, "data-check")
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as tf:
        tf.write(body)
        path = tf.name
    try:
        if existing:
            r = subprocess.run(["gh", "issue", "comment", str(existing),
                                "--body-file", path], capture_output=True, text=True)
            action = f"既存Issue #{existing} へコメント"
        else:
            r = subprocess.run(["gh", "issue", "create", "--title", title,
                                "--body-file", path, "--label", "data-check"],
                               capture_output=True, text=True)
            action = "Issueを新規作成"
        if r.returncode != 0:
            raise RuntimeError(f"gh による起票に失敗: {r.stderr.strip()}")
        print(f"{action}: {title}")
    finally:
        os.unlink(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--watchlist", required=True)
    ap.add_argument("--snapshot", required=True)
    args = ap.parse_args()

    if os.environ.get("DATA_CHECK_ENABLED", "true").lower() == "false":
        print("DATA_CHECK_ENABLED=false のためスキップします。")
        return 0

    app_id = os.environ.get("ESTAT_APP_ID", "")
    if not app_id:
        print("ESTAT_APP_ID が未設定のためスキップします"
              "（リポジトリの Settings → Secrets に登録すると有効になります）。")
        return 0

    with open(args.watchlist, encoding="utf-8") as fh:
        watch = json.load(fh)["watch"]

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    now_jst = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    date_str = datetime.now(JST).strftime("%Y-%m-%d")

    # 現在の状態を取得（監視コードごとに getStatsList）
    current = {}   # statsDataId -> table info
    mesh_appeared = []
    for w in watch:
        code = w["stats_code"]
        tables = list_tables(app_id, code)
        for tid, info in tables.items():
            info.setdefault("stats_code", code)
            current[tid] = info
        if w.get("mode") == "new_tables_mesh":
            mesh = list_tables(app_id, code, search_kind=2)
            if mesh:
                mesh_appeared = list(mesh.values())

    first_run = not os.path.exists(args.snapshot)
    old = {}
    if not first_run:
        with open(args.snapshot, encoding="utf-8") as fh:
            old = json.load(fh).get("tables", {})

    events = []  # (種別, 統計名, 内容)
    if not first_run:
        for w in watch:
            name = w["stats_name"]
            for tid in w.get("stats_data_ids", []):
                if tid in old and tid in current:
                    o, n = old[tid], current[tid]
                    changed = [f for f in ("open_date", "survey_date")
                               if o.get(f) != n.get(f)]
                    if changed:
                        desc = "、".join(f"{f}: {o.get(f)} → {n.get(f)}" for f in changed)
                        events.append(("監視表の更新", name, f"表ID {tid}（{n['title']}）: {desc}"))
                elif tid in old and tid not in current:
                    events.append(("監視表が見当たらない", name,
                                   f"表ID {tid} が getStatsList の結果にありませんでした"))
            keywords = w.get("new_table_keywords", [])
            if keywords:
                known_ids = set(old)
                for tid, info in current.items():
                    if info["stats_code"] != w["stats_code"] or tid in known_ids:
                        continue
                    if tid in w.get("stats_data_ids", []):
                        continue
                    if any(kw in info["title"] for kw in keywords):
                        events.append(("新しい表の出現", name,
                                       f"表ID {tid}（{info['title']}、調査年 {info['survey_date']}）"))
        if mesh_appeared and not any(
                t.get("stats_code") == "00200511" for t in old.values()):
            events.append(("地域メッシュ統計の出現", "経済センサス（地域メッシュ統計）",
                           f"searchKind=2 で {len(mesh_appeared)} 件の表が見つかりました。"
                           "API収録が始まった可能性があるため、取得の再検討をお願いします"))

    if first_run:
        os.makedirs(os.path.dirname(args.snapshot) or ".", exist_ok=True)
        with open(args.snapshot, "w", encoding="utf-8") as fh:
            json.dump({"format_version": 1, "taken_at": now_utc, "tables": current},
                      fh, ensure_ascii=False, indent=1, sort_keys=True)
        print(f"初回：スナップショットを作成しました（{len(current)}表）。Issueは作りません。")
        return 0

    if not events:
        print("差分はありませんでした。")
        return 0

    names = "・".join(sorted({e[1] for e in events}))
    title = f"{TITLE_PREFIX}（{names}）{date_str}"
    lines = [f"e-Stat の自動検知です。検知日時：{now_jst}（JST）",
             "これは自動検知です。データの再取得やアプリへの反映は、人の判断で行ってください。", "",
             "| 種別 | 統計 | 内容 |", "|---|---|---|"]
    for kind, name, desc in events:
        lines.append(f"| {kind} | {name} | {desc.replace('|', '｜')} |")
    lines.append("")
    lines.append("出典：e-Stat API（getStatsList）")
    post_issue(title, "\n".join(lines))

    with open(args.snapshot, "w", encoding="utf-8") as fh:
        json.dump({"format_version": 1, "taken_at": now_utc, "tables": current},
                  fh, ensure_ascii=False, indent=1, sort_keys=True)
    print("スナップショットを更新しました。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        # 公開リポジトリでは Actions ログが誰でも閲覧できるため、
        # 例外文字列に万一 appId（URLクエリ由来）が含まれても出さないよう伏せる。
        msg = str(e)
        _secret = os.environ.get("ESTAT_APP_ID", "")
        if _secret:
            msg = msg.replace(_secret, "***")
        print(f"ERROR: {msg}", file=sys.stderr)
        sys.exit(1)
