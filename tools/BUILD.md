# ビルド手順メモ

正本は Muse 上の公開用アーティファクト（統計地図化アプリ 公開用）。このリポジトリは配布用の写しであり、ここで直接編集しない。

1. WEB版：公開用アーティファクトを単一HTMLに書き出し、リポジトリのルートの `index.html` に置く（ユーザーサイトのためルート公開）。
2. 単一HTML：同じファイルを `downloads/stat-map-public.html` に置く。
3. APK：`~/workspace/apkbuild/project_pub/` で公開用HTMLを assets に入れ、パッケージ `jp.local.toukeichizu.pub` でビルド・署名（本体版と同じ鍵）し、`downloads/stat-map-app-public.apk` に置く。
4. 公開前に `data/manifest.yaml` とアプリ内台帳の状態が一致していることを確認する。
