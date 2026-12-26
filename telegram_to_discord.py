import os
import time
import requests
import json
from telethon import TelegramClient
from telethon.sessions import StringSession
import re
from datetime import timezone, timedelta
from dotenv import load_dotenv

# --- .env 読み込み ---
load_dotenv()

# --- Telegram API ---
api_id = int(os.getenv("TG_API_ID"))
api_hash = os.getenv("TG_API_HASH")
session_string = os.getenv("SESSION_STRING")
client = TelegramClient(StringSession(session_string), api_id, api_hash)

# --- Discord Webhook ---
webhooks = {
    "KudasaiJP": {
        "summary": os.getenv("WEBHOOK_KUDASAI_SUMMARY"),
        "full": os.getenv("WEBHOOK_KUDASAI_FULL")
    },
    "Basedshills28": {"full": os.getenv("WEBHOOK_BASEDSHILLS")},
    "zeegeneracy": {"full": os.getenv("WEBHOOK_ZEGENERACY")},
    "PowsGemCalls": {"full": os.getenv("WEBHOOK_POWSGEMCALLS")}
}

channels = list(webhooks.keys())

# --- Gemini API ---
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = "gemini-flash-lite-latest"
GEMINI_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"

# --- JST ---
JST = timezone(timedelta(hours=9))

# --- DB (GitHub Gistを利用する方法) ---
GIST_ID = os.getenv("GIST_ID")
GIST_TOKEN = os.getenv("GIST_TOKEN")
GIST_URL = f"https://api.github.com/gists/{GIST_ID}"
HEADERS = {
    "Authorization": f"token {GIST_TOKEN}",
    "Accept": "application/vnd.github.com"
}
FILENAME = "last_ids.json"

_last_ids_cache = {}

def load_last_ids_from_gist():
    global _last_ids_cache
    try:
        res = requests.get(GIST_URL, headers=HEADERS, timeout=15)
        res.raise_for_status()
        gist_data = res.json()
        if FILENAME in gist_data["files"]:
            content = gist_data["files"][FILENAME]["content"]
            _last_ids_cache = json.loads(content)
            print(f"Gistからlast_idsを読み込みました: {_last_ids_cache}")
        else:
            print(f"Gistに {FILENAME} が見つかりません。初回実行として扱います。")
            _last_ids_cache = {}
    except Exception as e:
        print(f"❌ Gistからの読み込みに失敗: {e}")
        _last_ids_cache = {}

def update_gist():
    try:
        data = {
            "files": {
                FILENAME: {
                    "content": json.dumps(_last_ids_cache, indent=2)
                }
            }
        }
        res = requests.patch(GIST_URL, headers=HEADERS, json=data, timeout=15)
        res.raise_for_status()
        print(f"Gistへのlast_idsの書き込みに成功: {_last_ids_cache}")
    except Exception as e:
        print(f"❌ Gistへの書き込みに失敗: {e}")

def get_last_id(channel):
    return _last_ids_cache.get(channel, 0)

def update_last_id(channel, last_id):
    _last_ids_cache[channel] = last_id
# --- DB処理ここまで ---

def gemini_translate_ja(text, context_label="全文"):
    if not text or not text.strip():
        return text
    if not GEMINI_API_KEY:
        print(f"翻訳スキップ ({context_label}): GEMINI_API_KEY 未設定")
        return text

    prompt = (
        "次のテキストを自然な日本語に翻訳してください。"
        "すでに日本語なら意味を保ったまま整え、URLやティッカー記号・数値は変えないでください。"
        "訳文のみを出力してください。\n\n"
        f"{text}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}]
    }
    try:
        time.sleep(1.0)  # 無料枠のRPM制限対策
        res = requests.post(
            GEMINI_URL,
            params={"key": GEMINI_API_KEY},
            json=payload,
            timeout=30
        )
        res.raise_for_status()
        data = res.json()
        candidates = data.get("candidates", [])
        if not candidates:
            return text
        parts = candidates[0].get("content", {}).get("parts", [])
        translated = "".join(p.get("text", "") for p in parts).strip()
        return translated if translated else text
    except Exception as e:
        print(f"翻訳スキップ ({context_label}): {e}")
        return text

def translate(text):
    return gemini_translate_ja(text, "全文")

def auto_summary(text, dt, sender):
    keywords = (
        r"entry|long|short|buy|sell|SL|TP|指値|成行|利確|損切り|dip|ロング|ショート|meme|ath|"
        r"エアドロ|抽選|タスク|〆切|締切|whitelist|フォーム|KYC|ステーキング|ポイ活|稼ぎ|done|どね|"
        r"ステーキ|🥩|くうう|👀|気になる|神|ama|あま|天才|つおい|やば|脳死"
    )
    sentences = text.split(". ")
    filtered = [s for s in sentences if re.search(keywords, s, re.IGNORECASE)]

    pattern = r"\d+(\.\d+)?\s?(BTC|ETH|USDT|ADA)"
    filtered += [m.group(0) for m in re.finditer(pattern, text)]

    if filtered:
        summary_text = " | ".join(filtered)
        translated_summary = gemini_translate_ja(summary_text, "要約")
        return f"[{dt}] @{sender} [要約] " + translated_summary
    return ""

async def process_channel(channel):
    last_id = get_last_id(channel)
    new_last_id = last_id

    messages = []
    async for message in client.iter_messages(channel, offset_id=last_id, reverse=True, limit=1000):
        if message.text:
            jst_time = message.date.astimezone(JST)
            formatted_time = jst_time.strftime("%Y-%m-%d %H:%M:%S")

            sender_obj = await message.get_sender()
            sender = sender_obj.username if sender_obj and sender_obj.username else "Unknown"

            messages.append((message.id, message.text, formatted_time, sender))
            new_last_id = message.id

    if not messages:
        print(f"[{channel}] 新規メッセージなし")
        return

    if channel == "KudasaiJP":
        summaries = [auto_summary(m[1], m[2], m[3]) for m in messages]
        summaries = [s for s in summaries if s]
        if summaries:
            try:
                content = "\n".join(summaries)
                if len(content) > 2000:
                    content = content[:1990] + "..."
                requests.post(webhooks[channel]["summary"], json={"content": content}, timeout=15)
                print(f"[{channel}] summary 送信 OK up to {new_last_id}")
            except Exception as e:
                print(f"❌ {channel} summary 送信失敗: {e}")

    full_texts = []
    for _, text, formatted_time, sender in messages:
        translated = translate(text)
        full_texts.append(f"[{formatted_time}] @{sender}:\n{translated}")

    try:
        chunk_size = 1900
        chunk = []
        current_length = 0
        for line in full_texts:
            line_len = len(line.encode('utf-8')) + 1
            if current_length + line_len > chunk_size and chunk:
                requests.post(webhooks[channel]["full"], json={"content": "\n".join(chunk)}, timeout=15)
                chunk = [line]
                current_length = line_len
            else:
                chunk.append(line)
                current_length += line_len

        if chunk:
            requests.post(webhooks[channel]["full"], json={"content": "\n".join(chunk)}, timeout=15)

        print(f"[{channel}] full 送信 OK up to {new_last_id}")
    except Exception as e:
        print(f"❌ {channel} full 送信失敗: {e}")

    update_last_id(channel, new_last_id)
    print(f"[{channel}] last_id 更新 {new_last_id}")

async def main():
    load_last_ids_from_gist()
    for channel in channels:
        await process_channel(channel)
    update_gist()

with client:
    client.loop.run_until_complete(main())
