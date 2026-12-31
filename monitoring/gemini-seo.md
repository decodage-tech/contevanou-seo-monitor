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
5. `node --test monitoring/test-gemini-seo.mjs monitoring/test_gemini_provider.mjs` と `python3 -m unittest monitoring.test_gemini_queue` で、無料枠、商品選定、再取得失敗からの再開を確認する。サイトマップと既存のAI監視の回帰テストも実行する。
6. すべての検証合格後に、既存GitHubワークフローのシークレット `CONTEVANOU_GEMINI_SEO_ADMIN_TOKEN` を設定し、リポジトリ変数 `CONTEVANOU_GEMINI_SEO_ENABLED` を `true` にする。日次の公開監視で日英サイトマップから最大10商品を登録する。同じワークフローが毎時04・19・34・49分を目安にWorkerを呼び、各回で最大1商品を処理する。定期実行の開始から15分以内に重複起動した場合はD1が次の処理を見送る。定期起動はGitHub側に集約する。

既存環境への反映は、D1に更新版の `gemini-seo-snapshot.sql` を再適用し、Workerを更新してからGitHub側のコードを切り替える。旧コードで当日の選定が済んでいる場合、新コードでの選定は日本時間の翌日から開始する。固定パイロットを再実行する場合は、指定のパイロットブランチにも選定予約を反映してから手動起動する。

## 保留と再開

- APIの429やアプリ側の日次上限に達した処理はD1に保留される。短時間の制限は再試行時刻、日次制限は米国太平洋時間の午前0時を基準に再開する。
- 商品選定は日本時間で1日1回、再取得を含めて最大10件。再取得は最大5件とし、候補があれば残りを新規商品に使う。選定開始後に再実行された場合は翌日の枠を待つ。
- 日英ページの再取得に失敗した商品はD1に `public_evidence_renewal_failed` を記録し、72時間以上空けて再確認する。保留中は新規候補にも含めず、再確認できた場合は元のジョブに新しい公開データを登録する。プロバイダーが指定した待機時刻が残るときはその時刻を維持する。
- 無料枠の利用資格やキー設定が原因の場合はD1のゲートが停止する。AI Studioで無料枠とキーを再確認してから、`gemini_seo_gate` の `halted` を解除する。
- 緊急停止は `GEMINI_SEO_MODE=off` と監視リポジトリ変数の無効化で行う。
- Shopifyの価格、商品情報、テーマ、Googleビジネスプロフィールへの反映は、診断を確認して承認した変更として扱う。

## 管理用ルート

| 管理操作 | メソッドとパス |
| --- | --- |
| キュー登録 | POST `/__seo/gemini/queue` にバッチID、品番に対応するハンドル、検証済みの公開項目、検証時刻 |
| 日次の商品選定を開始 | POST `/__seo/gemini/selection` |
| 再取得候補を確認 | GET `/__seo/gemini/refresh` |
| 再取得できなかった商品を保留 | POST `/__seo/gemini/refresh` に失敗したハンドル |
| 定期実行から1件処理 | POST `/__seo/gemini/run?scheduled=1` |
| 手動パイロットの単発実行 | POST `/__seo/gemini/run` |
| バッチの状況と下書き確認 | GET `/__seo/gemini?batch=<batch>` |

管理用ルートには `Authorization: Bearer` ヘッダーが必要。ブラウザー、監視ログ、GitHubの公開ファイルにキーや診断データを記録しない。
