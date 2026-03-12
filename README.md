# LINEペア専用意思確認Bot (AWS Serverless)

指定時刻（12:00 JST）にペア同士で「する・しない」の意思確認を行うLINE Botです。AWS SAMを用いて、サーバーレスアーキテクチャで構築されており、月額運用コストを限りなく無料（0円）に近づける設計にしています。

## 概要・アーキテクチャ図の説明

- **API Gateway (HTTP API)**
  - REST APIよりも安価なHTTP APIを使用し、LINE Messaging APIからのWebhookリクエストを受信します。
- **AWS Lambda (Python 3.12)**
  - `WebhookFunction`: メッセージ（連携キー生成・入力）やPostback（回答受信、催促通知）を処理します。
  - `BatchPushFunction`: EventBridgeによって毎日12:00（JST）に起動し、全ペアへFlex Messageを一斉送信し、当日の回答ステータスをリセットします。
- **Amazon DynamoDB (オンデマンド)**
  - `Users` テーブル: ユーザーのLINE IDとペアリング状況（現在発行中の連携キーや、連携後のペアID）を管理。
  - `Pairs` テーブル: ペアリングされた2人の情報と、当日の「する/しない」の回答状況を管理。
- **Amazon EventBridge**
  - Schedulerを用いて、cron式 `cron(0 3 * * ? *)` (UTCの12:00 JSTに相当) で動作。

※ DynamoDBの「オンデマンドキャパシティ」は、もし完全な無料枠内に抑えたい場合は「プロビジョニング済み（WCU/RCU 25以下）」に変更することをお勧めします。

## DynamoDB テーブル設計

### Users テーブル (Partition Key: `user_id`)
| 属性名 | 型 | 説明 |
|---|---|---|
| `user_id` | String | LINEのユーザーID（必須） |
| `pair_id` | String | ペア連携完了後に紐付くPairsテーブルのID |
| `pairing_key` | String | 連携キー発行中のみ保持する6桁の数字 |

### Pairs テーブル (Partition Key: `pair_id`)
| 属性名 | 型 | 説明 |
|---|---|---|
| `pair_id` | String | ペアを一意に識別するID (UUID) |
| `user1_id` | String | ペアとなるユーザー1のLINE ID |
| `user2_id` | String | ペアとなるユーザー2のLINE ID |
| `user1_answer` | String | ユーザー1の当日の回答（"yes" または "no" / 未回答はnull） |
| `user2_answer` | String | ユーザー2の当日の回答（"yes" または "no" / 未回答はnull） |
| `last_sent_date`| String | 最後に配信・リセットを行った日付 (YYYY-MM-DD JST) |

## デプロイのポイント

1. **環境変数の管理**
   LINEの `Channel Secret` と `Channel Access Token` を、AWS Systems Manager Parameter Storeに保存し、SAMテンプレートから安全に解決する設計としています。
   - `LINE_CHANNEL_ACCESS_TOKEN`
   - `LINE_CHANNEL_SECRET`
   ※ SAMデプロイ時の引数で渡すか、パラメータストアに手動で作成してください。

2. **EventBridgeスケジューラのタイムゾーンと設定**
   `template.yaml` 内で `ScheduleExpressionTimezone: Asia/Tokyo` を指定していますが、cron時刻自体はUTCで記述する必要があります。
   JST 12:00 は UTC 03:00 のため、`cron(0 3 * * ? *)` と指定しています。

3. **デプロイやローカルでのビルド**
   SAM CLIを利用してビルド・デプロイを行います。
   ```bash
   # パッケージのインストール
   cd src && pip install -r requirements.txt -t .
   
   # 一つ上のディレクトリへ戻り、ビルド＆デプロイ
   cd ..
   sam build
   sam deploy --guided
   ```
