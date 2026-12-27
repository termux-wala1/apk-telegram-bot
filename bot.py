import os
import re
import json
import base64
import threading
import requests
from flask import Flask, request, jsonify

app = Flask(__name__)

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
API_KEY = os.environ.get("API_KEY") or os.environ["OPENROUTER_API_KEY"]
API_URL = os.environ.get("API_URL", "https://openrouter.ai/api/v1/chat/completions")
GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]
GITHUB_REPO = os.environ.get("GITHUB_REPO", "termux-wala1/devine-bot")
BRANCH = os.environ.get("GITHUB_BRANCH", "main")
WORKFLOW_FILE = os.environ.get("WORKFLOW_FILE", "build-apk.yml")
OWNER_ID = os.environ.get("OWNER_ID", "")              # tumhari Telegram ID
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")  # koi bhi lamba random word

MAIN_KT_PATH = "app/src/main/java/dev/aimkit/MainActivity.kt"
MAIN_XML_PATH = "app/src/main/res/layout/activity_main.xml"

PRIMARY_MODEL = os.environ.get("MODEL", "qwen/qwen-2.5-coder-32b-instruct")
MANIFEST_PATH = "app/src/main/AndroidManifest.xml"
FALLBACK_MODEL = os.environ.get("FALLBACK_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free")

CHAT_PROMPT = (
    "You are a coding assistant for a beginner. Reply in the user's language. "
    "Answer questions in plain words. No code unless the user asks for it. "
    "If the user wants an app, ask 2-3 short questions about features and screens. "
    "When the idea is clear, summarise it and tell them to send /build."
)

BUILD_PROMPT = (
    "You are a senior Android developer. Build the app discussed in this "
    "conversation with EVERY requested feature fully working. No placeholders, "
    "no TODOs, no fake buttons.\n"
    "Design: modern and clean. One accent colour that suits the app, 16-24dp "
    "spacing, large title, rounded cards and buttons (use GradientDrawable in "
    "Kotlin), readable text sizes, ScrollView where needed, empty states. "
    "Several screens may be shown by switching view visibility. Save user data "
    "with SharedPreferences. Validate input.\n"
    "Rules: one activity named MainActivity, package dev.aimkit, "
    "AppCompatActivity, layout activity_main. Use only the Android SDK and "
    "AppCompat. No other libraries, drawables or string resources. Every view "
    "id used in Kotlin must exist in the XML.\n"
    "Return ONLY valid JSON with keys 'app_name' (short, unique to this app), "
    "'kotlin' and 'xml'. No markdown fences."
)

history = {}  # restart hone par khali ho jati hai


def tg_send(chat_id, text):
    for i in range(0, len(text), 4000):
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": chat_id, "text": text[i:i + 4000]},
            timeout=20,
        )


def ask_model(model, messages):
    res = requests.post(
        API_URL,
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"model": model, "messages": messages, "temperature": 0.2},
        timeout=240,
    )
    if res.status_code != 200:
        raise RuntimeError(f"{res.status_code}: {res.text[:300]}")
    return res.json()["choices"][0]["message"]["content"].strip()


def chat_reply(messages):
    last = ""
    for model in (PRIMARY_MODEL, FALLBACK_MODEL):
        try:
            return ask_model(model, [{"role": "system", "content": CHAT_PROMPT}] + messages)
        except Exception as e:
            last = f"{model} -> {e}"
            print(last, flush=True)
    raise RuntimeError(f"Dono models fail ho gaye. {last}")


def generate_code(messages):
    full = (
        [{"role": "system", "content": BUILD_PROMPT}]
        + messages
        + [{"role": "user", "content": "Now return the JSON for this app."}]
    )
    for model in (PRIMARY_MODEL, FALLBACK_MODEL):
        try:
            raw = ask_model(model, full)
            raw = re.search(r"\{.*\}", raw, re.DOTALL).group(0)
            data = json.loads(raw)
            return data["app_name"], data["kotlin"], data["xml"], model
        except Exception as e:
            print(model, e)
    raise RuntimeError("Models fail hue ya JSON galat aaya. /build dobara bhejo.")


def gh_headers():
    return {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }


def github_put_file(path, content, message):
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{path}"
    payload = {
        "message": message,
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "branch": BRANCH,
    }
    r = requests.get(f"{url}?ref={BRANCH}", headers=gh_headers(), timeout=20)
    if r.status_code == 200:
        payload["sha"] = r.json()["sha"]
    requests.put(url, headers=gh_headers(), json=payload, timeout=30).raise_for_status()


def set_app_name(name):
    name = re.sub(r"[^\w \-]", "", name).strip()[:30]
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{MANIFEST_PATH}?ref={BRANCH}"
    r = requests.get(url, headers=gh_headers(), timeout=20)
    r.raise_for_status()
    old = base64.b64decode(r.json()["content"]).decode("utf-8")
    new = re.sub(r'android:label="[^"]*"', lambda m: f'android:label="{name}"', old)
    if name and new != old:
        github_put_file(MANIFEST_PATH, new, f"bot: app name {name}")


def trigger_workflow():
    url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/{WORKFLOW_FILE}/dispatches"
    requests.post(url, headers=gh_headers(), json={"ref": BRANCH}, timeout=20).raise_for_status()


def handle(chat_id, text):
    msgs = history.setdefault(chat_id, [])
    try:
        if text == "/build":
            if not msgs:
                tg_send(chat_id, "Pehle app ka idea batao, phir /build bhejo.")
                return
            tg_send(chat_id, "Code generate kar raha hoon...")
            name, kt, xml, model = generate_code(msgs)
            github_put_file(MAIN_KT_PATH, kt, f"bot: update MainActivity ({model})")
            github_put_file(MAIN_XML_PATH, xml, f"bot: update layout ({model})")
            set_app_name(name)
            trigger_workflow()
            tg_send(chat_id, f"{name}: APK build start ho gaya ({model})\nhttps://github.com/{GITHUB_REPO}/actions")
        else:
            msgs.append({"role": "user", "content": text})
            reply = chat_reply(msgs[-12:])
            msgs.append({"role": "assistant", "content": reply})
            del msgs[:-12]
            tg_send(chat_id, reply)
    except Exception as e:
        tg_send(chat_id, f"Error: {e}")


@app.get("/")
def health():
    return "OK", 200


@app.post("/webhook")
def webhook():
    if WEBHOOK_SECRET and request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
        return "forbidden", 403

    data = request.get_json(silent=True) or {}
    msg = data.get("message")
    if not msg:
        return jsonify({"ok": True})

    chat_id = msg["chat"]["id"]
    user_id = str(msg.get("from", {}).get("id", ""))
    text = (msg.get("text") or "").strip()

    if user_id != OWNER_ID:
        tg_send(chat_id, f"Private bot. Tumhari ID: {user_id}")
    elif text in ("/start", "/help"):
        tg_send(chat_id, "Sawaal pucho ya app idea batao.\n/build = APK banao\n/new = nayi baat shuru")
    elif text == "/new":
        history.pop(chat_id, None)
        tg_send(chat_id, "Theek hai, naya idea batao.")
    elif text:
        # background me chalao, warna Telegram same message dobara bhejta hai
        threading.Thread(target=handle, args=(chat_id, text), daemon=True).start()

    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
    
