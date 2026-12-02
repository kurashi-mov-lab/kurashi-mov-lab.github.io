#!/usr/bin/env python3
"""公開サイト（GitHub Pages）の死活確認。

使い方: python3 check_site.py

- https://kurashi-mov-lab.github.io/ を取得し、HTTP 200・サイズ範囲・
  タイトル文字列の有無を確認する。
- 正常な回は何もしない。異常な回だけ Issue を起票（または既存Issueへコメント）。
- サイズ範囲は環境変数 SITE_MIN_BYTES / SITE_MAX_BYTES で変更可能
  （未設定時: 30MB〜70MB）。
- 依存は Python 標準ライブラリと gh CLI のみ。

終了コード: 0=正常（異常なし／起票完了）, 1=取得処理自体の異常
"""
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone, timedelta

URL = "https://kurashi-mov-lab.github.io/"
TITLE_MARKER = "統計地図化アプリ 公開用"
JST = timezone(timedelta(hours=9))
TITLE_PREFIX = "[自動検知] 公開サイトの確認で異常"


def find_open_issue():
    r = subprocess.run(
        ["gh", "issue", "list", "--label", "data-check", "--state", "open",
         "--limit", "100", "--json", "number,title"],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"gh issue list に失敗: {r.stderr.strip()}")
    for issue in json.loads(r.stdout or "[]"):
        if issue["title"].startswith(TITLE_PREFIX):
            return issue["number"]
    return None


def post_issue(title, body):
    existing = find_open_issue()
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
    if os.environ.get("DATA_CHECK_ENABLED", "true").lower() == "false":
        print("DATA_CHECK_ENABLED=false のためスキップします。")
        return 0

    min_bytes = int(os.environ.get("SITE_MIN_BYTES") or 30_000_000)
    max_bytes = int(os.environ.get("SITE_MAX_BYTES") or 70_000_000)
    now_jst = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    date_str = datetime.now(JST).strftime("%Y-%m-%d")

    problems = []
    status = None
    body = b""
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "stat-map-data-check/1.0"})
        with urllib.request.urlopen(req, timeout=300) as resp:
            status = resp.status
            body = resp.read()
    except Exception as e:
        problems.append(f"取得に失敗しました（{e}）")

    if status is not None and status != 200:
        problems.append(f"HTTPステータスが {status} でした")
    if body:
        size = len(body)
        if not (min_bytes <= size <= max_bytes):
            problems.append(f"サイズが想定範囲外です（{size:,} バイト、想定 {min_bytes:,}〜{max_bytes:,}）")
        if TITLE_MARKER not in body.decode("utf-8", errors="ignore"):
            problems.append(f"タイトル文字列「{TITLE_MARKER}」が本文に見つかりませんでした")

    if not problems:
        print(f"正常でした（HTTP {status}、{len(body):,} バイト）。")
        return 0

    desc = "／".join(p.split("（")[0] for p in problems)
    title = f"{TITLE_PREFIX}（{desc}）{date_str}"
    body_md = "\n".join([
        f"公開サイトの自動確認で異常を検知しました。検知日時：{now_jst}（JST）",
        "これは自動検知です。サイトの状態を人の目でも確認してください。", "",
        *[f"- {p}" for p in problems],
        "",
        f"対象：{URL}",
    ])
    post_issue(title, body_md)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
