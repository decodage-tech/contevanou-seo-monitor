# CONTÉVANOU Gemini診断の運用

既存のCloudflare Worker、D1、GitHubの公開SEO監視に統合する。公開SEO監視は既存の日英サイトマップで選んだ商品を本番ストアから匿名で取得し、検証済みの公開項目をD1に渡す。承認前の診断結果はD1のレビュー待ちに保存する。

## 対象と優先順位

- 英語は東京での来店・試着計画、日本語は代々木・新宿周辺での店舗発見を優先する。
- SEO、MEO、AEO、GEO、翻訳、画像ALT、内部リンク、インバウンド来店導線を日英で診断する。
- モデルに渡す内容は公開商品名、品番、許可した仕様、画像ALTから抽出した特徴、検証済みの公式リンクに限定する。HTMLは公開ページの検証時に処理し、D1には抽出項目と検証時刻を保存する。
- 出力は読者向けの公開文案として確認する。GBPの現況、地図順位、AIによる回答への掲載、画像の色や仕上げに根拠不足があれば、追加確認として扱う。

## 検証と本番稼働

1. Google AI Studioで既存の専用プロジェクトが無料枠で、請求アカウント未連携であることと、Gemini 3.5 Flash-Liteの現在の上限を確認する。
2. 既存Workerのバージョンと既存D1バインディングを確認する。D1に `gemini-seo.sql` と `gemini-seo-snapshot.sql` を適用し、既存Workerのexportに `withGeminiSeo(existingWorker)` を組み込む。
3. Cloudflareのシークレットとして `GEMINI_SEO_KEY` と `GEMINI_SEO_ADMIN_TOKEN` を保存する。設定値として、確認済みプロジェクトIDを `GEMINI_SEO_FREE_PROJECT`、稼働方式を `GEMINI_SEO_MODE=free-only`、公開確認済みデータのみ利用する `GEMINI_SEO_SOURCE=verified-d1`、診断の日次上限を承認済みの `GEMINI_SEO_DAILY_LIMIT=20` に設定する。
4. 指定ブランチの手動パイロットで `gemini-pilot.json` の10件の日英ページを再取得する。公開ページの検証を全件通過したら既存D1へ検証済み情報を登録し、日英の文案、品番・仕様・価格、ALTと誘導先の根拠を全件点検する。
5. `node --test monitoring/test-gemini-seo.mjs monitoring/test_gemini_provider.mjs` で無料枠の扱いと既存処理を確認する。サイトマップと既存のAI監視の回帰テストも実行する。
6. すべての検証合格後に、既存Workerに15分間隔のCron（1回につき最大1商品）を設定する。既存GitHubワークフローのシークレット名 `CONTEVANOU_GEMINI_SEO_ADMIN_TOKEN` を設定してから、リポジトリ変数 `CONTEVANOU_GEMINI_SEO_ENABLED` を `true` にする。監視は既存の日英サイトマップ一覧から1日10件を登録する。再試行の余裕として、無料枠を確認したうえで診断用の上限を1日20件にできる。

## 保留と再開

- APIの429やアプリ側の日次上限に達した処理はD1に保留される。短時間の制限は再試行時刻、日次制限は米国太平洋時間の午前0時を基準に再開する。
- 保留が長引いた場合は、既存の公開SEO監視で同じ商品の日英ページを再確認し、元のジョブに新しい公開データを登録する。公開状態を再確認できるまでモデル送信を保留する。
- 無料枠の利用資格やキー設定が原因の場合はD1のゲートが停止する。AI Studioで無料枠とキーを再確認してから、`gemini_seo_gate` の `halted` を解除する。
- 緊急停止は `GEMINI_SEO_MODE=off` と監視リポジトリ変数の無効化で行う。
- Shopifyの価格、商品情報、テーマ、Googleビジネスプロフィールへの反映は、診断を確認して承認した変更として扱う。

## 管理用ルート

| 管理操作 | メソッドとパス |
| --- | --- |
| キュー登録 | POST `/__seo/gemini/queue` にバッチID、品番に対応するハンドル、検証済みの公開項目、検証時刻 |
| 保留中に再取得する商品 | GET `/__seo/gemini/refresh` |
| 単発実行 | POST `/__seo/gemini/run` |
| バッチの状況と下書き確認 | GET `/__seo/gemini?batch=<batch>` |

管理用ルートには `Authorization: Bearer` ヘッダーが必要。ブラウザー、監視ログ、GitHubの公開ファイルにキーや診断データを記録しない。
