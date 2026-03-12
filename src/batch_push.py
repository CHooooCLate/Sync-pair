import os
import json
import logging
import boto3
from datetime import datetime, timezone, timedelta

from linebot.v3.messaging import (
    Configuration,
    ApiClient,
    MessagingApi,
    PushMessageRequest,
    FlexMessage,
    FlexContainer
)

logger = logging.getLogger()
logger.setLevel(logging.INFO)

channel_access_token = os.getenv('LINE_CHANNEL_ACCESS_TOKEN', '')
configuration = Configuration(access_token=channel_access_token)

dynamodb = boto3.resource('dynamodb')
pairs_table = dynamodb.Table(os.getenv('PAIRS_TABLE', 'Pairs'))

def get_flex_message_dict():
    """Flex Message の JSON 定義"""
    return {
        "type": "bubble",
        "body": {
            "type": "box",
            "layout": "vertical",
            "contents": [
                {
                    "type": "text",
                    "text": "本日の意思確認",
                    "weight": "bold",
                    "size": "xl",
                    "align": "center",
                    "color": "#1DB446"
                },
                {
                    "type": "text",
                    "text": "今日は「する」？「しない」？",
                    "margin": "md",
                    "align": "center",
                    "color": "#666666"
                }
            ]
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "height": "sm",
                    "action": {
                        "type": "postback",
                        "label": "する",
                        "data": "action=answer&ans=yes"
                    }
                },
                {
                    "type": "button",
                    "style": "secondary",
                    "height": "sm",
                    "color": "#E54545",
                    "action": {
                        "type": "postback",
                        "label": "しない",
                        "data": "action=answer&ans=no"
                    }
                },
                {
                    "type": "button",
                    "style": "link",
                    "height": "sm",
                    "action": {
                        "type": "postback",
                        "label": "催促する",
                        "data": "action=remind"
                    }
                }
            ]
        }
    }

def lambda_handler(event, context):
    try:
        JST = timezone(timedelta(hours=+9), 'JST')
        today_str = datetime.now(JST).strftime("%Y-%m-%d")

        # ペア情報をすべて取得（無料枠想定の小規模データとしスキャンを使用）
        scan_res = pairs_table.scan()
        pairs = scan_res.get('Items', [])

        flex_obj = FlexContainer.from_dict(get_flex_message_dict())
        message = FlexMessage(alt_text="本日の意思確認が届きました", contents=flex_obj)

        with ApiClient(configuration) as api_client:
            line_bot_api = MessagingApi(api_client)
            
            for pair in pairs:
                pair_id = pair['pair_id']
                user1 = pair.get('user1_id')
                user2 = pair.get('user2_id')
                
                # ペアの回答状況を初期化
                try:
                    pairs_table.update_item(
                        Key={'pair_id': pair_id},
                        UpdateExpression="SET user1_answer = :null_val, user2_answer = :null_val, last_sent_date = :today",
                        ExpressionAttributeValues={
                            ':null_val': None,
                            ':today': today_str
                        }
                    )
                except Exception as e:
                    logger.error(f"Failed to reset pair {pair_id}: {e}")
                    continue

                # 両者にプッシュ通知
                if user1:
                    try:
                        line_bot_api.push_message_with_http_info(
                            PushMessageRequest(
                                to=user1,
                                messages=[message]
                            )
                        )
                    except Exception as e:
                        logger.error(f"Push failed for user1 in pair {pair_id}: {e}")
                
                if user2:
                    try:
                        line_bot_api.push_message_with_http_info(
                            PushMessageRequest(
                                to=user2,
                                messages=[message]
                            )
                        )
                    except Exception as e:
                        logger.error(f"Push failed for user2 in pair {pair_id}: {e}")

        return {"statusCode": 200, "body": json.dumps("Success")}
    except Exception as e:
        logger.error(f"Batch push failed: {e}")
        return {"statusCode": 500, "body": str(e)}
