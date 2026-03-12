import os
import json
import uuid
import random
import logging
from datetime import datetime, timezone, timedelta
import urllib.parse
import boto3
from boto3.dynamodb.conditions import Attr

from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    Configuration,
    ApiClient,
    MessagingApi,
    ReplyMessageRequest,
    PushMessageRequest,
    TextMessage
)
from linebot.v3.webhooks import (
    MessageEvent,
    TextMessageContent,
    PostbackEvent
)

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# 認証情報の読み込み
channel_secret = os.getenv('LINE_CHANNEL_SECRET', '')
channel_access_token = os.getenv('LINE_CHANNEL_ACCESS_TOKEN', '')

configuration = Configuration(access_token=channel_access_token)
handler = WebhookHandler(channel_secret)

# DynamoDBリソース
dynamodb = boto3.resource('dynamodb')
users_table = dynamodb.Table(os.getenv('USERS_TABLE', 'Users'))
pairs_table = dynamodb.Table(os.getenv('PAIRS_TABLE', 'Pairs'))

def lambda_handler(event, context):
    """
    HTTP API (API Gateway)からのWebhookを受け取るエントリーポイント
    """
    signature = event.get('headers', {}).get('x-line-signature')
    body = event.get('body', '')

    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        return {
            'statusCode': 400,
            'body': json.dumps('Invalid signature')
        }
    except Exception as e:
        logger.error(f"Error handling webhook: {e}")
        return {
            'statusCode': 500,
            'body': json.dumps('Server error')
        }

    return {
        'statusCode': 200,
        'body': json.dumps('OK')
    }

@handler.add(MessageEvent, message=TextMessageContent)
def handle_message(event):
    """
    テキストメッセージイベント（ペアリング機能）
    """
    user_id = event.source.user_id
    text = event.message.text.strip()
    
    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        
        # ユーザー状態の確認
        user_res = users_table.get_item(Key={'user_id': user_id})
        user_item = user_res.get('Item', {})
        
        if user_item.get('pair_id'):
            # すでにペアリング済みの場合は無視、またはリマインド
            line_bot_api.reply_message_with_http_info(
                ReplyMessageRequest(
                    reply_token=event.reply_token,
                    messages=[TextMessage(text="既にペアリング済みです。\n毎日12時に案内が届きます。")]
                )
            )
            return

        if text == "連携":
            # 連携キー（6桁）を発行
            pairing_key = str(random.randint(100000, 999999))
            
            users_table.put_item(Item={
                'user_id': user_id,
                'pairing_key': pairing_key
            })
            
            msg = (
                "連携キーを発行しました。\n"
                "相手にこのキー（6桁の数字）を伝えて、トーク画面に入力してもらってください。\n\n"
                f"【 {pairing_key} 】"
            )
            line_bot_api.reply_message_with_http_info(
                ReplyMessageRequest(
                    reply_token=event.reply_token,
                    messages=[TextMessage(text=msg)]
                )
            )
            
        elif text.isdigit() and len(text) == 6:
            # 入力されたキーを用いてペアリングを試みる
            scan_res = users_table.scan(
                FilterExpression=Attr('pairing_key').eq(text)
            )
            items = scan_res.get('Items', [])
            
            if not items:
                line_bot_api.reply_message_with_http_info(
                    ReplyMessageRequest(
                        reply_token=event.reply_token,
                        messages=[TextMessage(text="無効なキーです。もう一度確認してください。")]
                    )
                )
                return
            
            partner_item = items[0]
            partner_id = partner_item['user_id']
            
            if partner_id == user_id:
                line_bot_api.reply_message_with_http_info(
                    ReplyMessageRequest(
                        reply_token=event.reply_token,
                        messages=[TextMessage(text="自分のキーは入力できません。")]
                    )
                )
                return

            # ペアを作成
            pair_id = str(uuid.uuid4())
            pairs_table.put_item(Item={
                'pair_id': pair_id,
                'user1_id': partner_id,
                'user2_id': user_id,
                'user1_answer': None,
                'user2_answer': None,
                'last_sent_date': None
            })
            
            # Usersテーブルを更新し、連携キーを消去して紐付け情報をセット
            users_table.put_item(Item={'user_id': partner_id, 'pair_id': pair_id})
            users_table.put_item(Item={'user_id': user_id, 'pair_id': pair_id})
            
            # 双方へ通知
            line_bot_api.reply_message_with_http_info(
                ReplyMessageRequest(
                    reply_token=event.reply_token,
                    messages=[TextMessage(text="ペアリングが完了しました！\n毎日12時に意思確認メッセージが届きます。")]
                )
            )
            
            try:
                line_bot_api.push_message_with_http_info(
                    PushMessageRequest(
                        to=partner_id,
                        messages=[TextMessage(text="お相手とのペアリングが完了しました！\n毎日12時に意思確認メッセージが届きます。")]
                    )
                )
            except Exception as e:
                logger.error(f"Failed to push message to partner: {e}")
                
        else:
            line_bot_api.reply_message_with_http_info(
                ReplyMessageRequest(
                    reply_token=event.reply_token,
                    messages=[TextMessage(text="ペアリングするには「連携」と入力するか、相手から共有された6桁の連携キーを入力してください。")]
                )
            )

@handler.add(PostbackEvent)
def handle_postback(event):
    """
    Flex Message のボタン押下（する/しない/催促）を処理
    """
    user_id = event.source.user_id
    data = event.postback.data
    
    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        
        user_res = users_table.get_item(Key={'user_id': user_id})
        user_item = user_res.get('Item', {})
        pair_id = user_item.get('pair_id')
        
        if not pair_id:
            return

        pair_res = pairs_table.get_item(Key={'pair_id': pair_id})
        pair_item = pair_res.get('Item', {})
        if not pair_item:
            return

        is_user1 = (pair_item.get('user1_id') == user_id)
        my_role = 'user1_answer' if is_user1 else 'user2_answer'
        partner_role = 'user2_answer' if is_user1 else 'user1_answer'
        partner_id = pair_item.get('user2_id') if is_user1 else pair_item.get('user1_id')

        # data のパース (例: action=answer&ans=yes)
        parsed_data = dict(urllib.parse.parse_qsl(data))
        action = parsed_data.get('action')

        if action == 'answer':
            ans = parsed_data.get('ans')
            
            # 回答を保存
            pairs_table.update_item(
                Key={'pair_id': pair_id},
                UpdateExpression=f"SET {my_role} = :ans",
                ExpressionAttributeValues={':ans': ans}
            )
            
            # 保存結果から両者が回答したかを判定するため再取得
            updated_pair_res = pairs_table.get_item(Key={'pair_id': pair_id})
            updated_pair = updated_pair_res.get('Item', {})
            
            my_curr_ans = updated_pair.get(my_role)
            partner_curr_ans = updated_pair.get(partner_role)
            
            if my_curr_ans and partner_curr_ans:
                # 双方が回答済み
                try:
                    my_profile = line_bot_api.get_profile(user_id).display_name
                    partner_profile = line_bot_api.get_profile(partner_id).display_name
                except Exception:
                    my_profile = "あなた"
                    partner_profile = "パートナー"
                
                my_text = "する" if my_curr_ans == "yes" else "しない"
                partner_text = "する" if partner_curr_ans == "yes" else "しない"
                
                result_msg = f"【結果発表】\nあなた: {my_text}\n{partner_profile}さん: {partner_text}"
                
                line_bot_api.reply_message_with_http_info(
                    ReplyMessageRequest(
                        reply_token=event.reply_token,
                        messages=[TextMessage(text=result_msg)]
                    )
                )
                try:
                    line_bot_api.push_message_with_http_info(
                        PushMessageRequest(
                            to=partner_id,
                            messages=[TextMessage(text=f"お互いの回答が揃いました！\n【結果発表】\nあなた: {partner_text}\n{my_profile}さん: {my_text}")]
                        )
                    )
                except Exception as e:
                    logger.error(f"Failed to push result to partner: {e}")
            else:
                # 片方のみ
                line_bot_api.reply_message_with_http_info(
                    ReplyMessageRequest(
                        reply_token=event.reply_token,
                        messages=[TextMessage(text="回答を記録しました。相手の回答を待っています...")]
                    )
                )

        elif action == 'remind':
            my_curr_ans = pair_item.get(my_role)
            partner_curr_ans = pair_item.get(partner_role)
            
            if not my_curr_ans:
                line_bot_api.reply_message_with_http_info(
                    ReplyMessageRequest(
                        reply_token=event.reply_token,
                        messages=[TextMessage(text="まずはあなたから回答してください！")]
                    )
                )
            elif partner_curr_ans:
                line_bot_api.reply_message_with_http_info(
                    ReplyMessageRequest(
                        reply_token=event.reply_token,
                        messages=[TextMessage(text="相手はすでに回答済みです。")]
                    )
                )
            else:
                try:
                    line_bot_api.push_message_with_http_info(
                        PushMessageRequest(
                            to=partner_id,
                            messages=[TextMessage(text="パートナーがあなたの回答を待っています！\n本日の意思確認をお願いします🙏")]
                        )
                    )
                    line_bot_api.reply_message_with_http_info(
                        ReplyMessageRequest(
                            reply_token=event.reply_token,
                            messages=[TextMessage(text="相手に催促メッセージを送信しました。")]
                        )
                    )
                except Exception as e:
                    logger.error(f"Failed to send reminder: {e}")
