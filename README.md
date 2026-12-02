# kurashi-mov-lab.github.io

統計地図化アプリ（公開用プロファイル）の配布リポジトリ。GitHub Pagesのユーザーサイトとして、ルートでそのまま公開する。

## 構成

- `index.html` — アプリ本体（GitHub Pagesで公開）
- `robots.txt` — 検索エンジン向けの掲載回避
- `downloads/` — 単一HTMLとAPKの置き場
- `data/manifest.yaml` — 収録データのライセンス台帳（公開用プロファイル基準）
- `tools/` — ビルド手順のメモ

## 形態

1つの正本（アプリ本体）から、WEB版（このサイト）／単一HTML（downloads/）／APK（downloads/）の3形態を出す。

## 注意

- 公開用プロファイルでは、ライセンス上の理由で気象メッシュとGTFS時刻表集計を含まない。スコアは本体版と定義が異なる「公開用スコア」。
- 詳細なデータの出自・加工・課題はアプリ内「はじめに」の台帳に記載。
