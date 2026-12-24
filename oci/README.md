# CONTÉVANOU OCI業務監視

OCI東京リージョンに置くDocker Compose構成です。PostgreSQLに監視結果を保存します。実行時刻は日本時間です。

## 起動前の確認

OCIコンソールで契約、ホームリージョン、テナンシー全体のA1使用量、E2 Micro使用台数、ブート・ブロックボリューム合計、イメージのAlways Free表示を確認します。東京の`VM.Standard.A1.Flex`を2 OCPU、12 GB、ブート50 GBで運用する場合、31日でも1,488 OCPU時間・8,928 GB時間です。既存リソースと合算して対象テナンシーの無料範囲内に収めます。A1在庫不足時に使う`VM.Standard.E2.1.Micro`は、PostgreSQLと軽量な監視・管理画面から始めます。

専用のOCIネットワークでHTTPS送信とCloudflare Tunnelの送信を許可します。SSHが必要な場合は鍵認証で、管理者の送信元だけにポート22を許可します。ポート5678・8780・5432への外部の受信は不要です。既存VCN・既存セキュリティリストを変更する必要はありません。

対象VMのホスト名を`contevanou-engine`に設定し、Ubuntuユーザーの鍵ログインを確認します。このリポジトリの検証済みコミットをVMの`/opt/contevanou-engine`等の永続パスに置いて、次を実行します。

```bash
sudo bash /opt/contevanou-engine/oci/bootstrap.sh
sudo docker compose -f /opt/contevanou-engine/oci/compose.yaml exec monitor python -m engine status
```

ホストの計測・バックアップタイマーはリポジトリの絶対パスを参照します。環境変数と認証情報の格納先はホストの`/etc/contevanou-engine`です。組織用APIの秘密ファイルをコンテナに渡す場合、ホスト側の親ディレクトリをroot専用にし、対象コンテナにだけ読み取り用でマウントします。n8nはA1で余裕を確認した後、`--profile automation up -d n8n`で起動します。初回オーナー登録はSSHで転送したローカルポート5678から行います。

## 監視と連携

| 処理 | 日本時間の実行枠 |
| --- | --- |
| 公開サイト・補完XMLの稼働 | 5分ごと |
| llms.txt、llms-full.txt、agents.md、UCP | 15分ごと |
| XML・巡回HTTP・DNS・Shopify・仕入先 | 1時間ごと |
| 日英SEO全体監査 | 2時 |
| 暗号化DBバックアップ | 3時30分 |
| GSC URL検査・Merchant API | 5時・5時30分 |
| Shopify翻訳・AIクロール・Ask MCP | 6時・6時15分・6時30分 |
| 市場価格・新作・日本限定 | 7時 |

全巡回は4本のXMLを展開して重複URLをまとめ、同じホストへの間隔を空けます。robots.txtと`Retry-After`を適用し、XMLの途中エラー時は最後に完全取得したURL集合を保持します。HTTP、canonical、hreflang、noindex、メタ情報、ALT、JSON-LD、GTIN・SKU・MPN、動画構造化データ、サイトマップとリンクを記録します。日英の自動照合は商品識別子、FAQ数、言語、翻訳欠落・更新フラグが中心です。

- Shopifyは`read_products`と、使用する場合は`read_inventory`、`read_locations`、`read_translations`の範囲で照会します。在庫Webhooksを有効にすると署名済みイベントを受け、5分枠でまとめて再照会します。`SHOPIFY_WEBHOOK_ENABLED=1`とショップドメインは`engine.env`と`dashboard.env`に設定し、Webhookの署名用秘密は`shopify-webhook`に保存します。店頭個別位置を照合する場合はShopifyで確認したロケーションIDを設定します。
- GSCは公式のURL Inspection APIで、登録状態とGoogle選択canonicalを保存します。サービスアカウントに対象GSCプロパティを付与します。Merchant CenterはMerchant API v1の処理済み商品を読み、公式フィードと公式Shopifyデータを突き合わせます。Merchant側には開発登録と閲覧権限が必要です。どちらも商品修正やインデックス登録リクエストは発行しません。
- 既存の`ai_sync/verify.py`と`ai_sync/monitor.py`を再利用します。現在のAsk実行枠と照合してから`ENGINE_ASK_AUDIT=1`に設定します。Cloudflare側はDNS・必要なAnalyticsおよびWorkersログの読み取り権限を使います。
- 価格・新作・仕入先の入力は`MARKET_SOURCES_FILE`から有効化します。許可済みJSONまたはCSVの入力を使用します。同じブランド・品番・状態の国内価格とChrono24掲載価格を照合し、円換算の参考差額を保存します。手数料・関税・送料を控除した利益とは区別します。新作の期間判定にはメーカーが確認した国内発売日を使います。

```json
[
  {"name":"許諾済み供給元","url":"https://example.com/watches.csv","hosts":["example.com"],"format":"csv","market":"supplier","permission_reference":"契約または公開API利用条件を参照"}
]
```

フィード項目は`brand,model,reference,condition,price,currency,stock,url,image_url,manufacturer_url,release_date,japan_limited,limited_count,list_price_jpy`です。`condition`は`new`、`unworn`、`used`、`market`は`japan`、`chrono24`、`supplier`、`manufacturer`を指定します。時刻・情報取得元・掲載価格は記録時に保存します。

構造化抽出は`docker compose run --rm extractor <許可済みURL> --format json`で利用します。`--format markdown`は取得済みのHTMLをCrawl4AIとPlaywrightでMarkdownへ変換します。抽出用コンテナのビルドは初回利用時だけ行い、常駐プロセスはありません。

## 管理画面と復旧

`monitor.contevanou.com`を使用する前にCloudflareで競合レコードの有無を確認し、指定管理者だけのCloudflare Accessアプリを先に設定します。その後、専用Tunnelを作成し、内部宛先を`http://dashboard:8080`に設定します。Tunnelトークンをホストの`/etc/contevanou-engine/tunnel-token`に保存し、`--profile tunnel up -d tunnel`で起動します。Cloudflare側の未認証ブロックと、管理者の認証後の表示を確認します。Shopify Webhookを受信する場合はパス`/webhooks/shopify`だけをWebhook送信元が到達できる構成にし、ダッシュボードはAccessで保護します。

OCI限度値を定期保存する場合は、既存の最小権限CLIプロファイルを使い、実在する制限名で`quota-check.py --availability-domain <AD> --limit <サービス:制限名>`を実行します。表示する値はOCIの割当APIから取得し、請求額はOCIの請求画面で照合します。

バックアップを有効にする場合は、復元用のage鍵をOCIの外で保管し、公開受取人だけを`/etc/contevanou-engine/backup-recipient`に保存します。バックアップは毎日作成して8日目に期限切れを削除します。OracleによるVM回収への備えとして、復元に用いる暗号化アーカイブの別保管先を確保します。復元確認は空の隔離データベースに`pg_restore --exit-on-error --no-owner`で行い、`runs`および`documents`の件数を元データと照合します。n8nを使う場合は暗号鍵も別に保管します。

公開監視・Shopify・Merchant・価格などは、新旧の数回の実行結果を照合した後に重複ジョブを移します。GSCの手動作業やコンテンツ公開の役割は、担当の処理単位で管理します。
