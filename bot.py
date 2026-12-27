import os
import re
import json
import base64
import requests
from flask import Flask, request, jsonify

app = Flask(__name__)

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
OPENROUTER_API_KEY = os.environ["OPENROUTER_API_KEY"]
GITHUB_TOKEN = os.environ["GITHUB_TOKEN"]
GITHUB_REPO = os.environ.get("GITHUB_REPO", "termux-wala1/devine-bot")
BRANCH = os.environ.get("GITHUB_BRANCH", "main")
WORKFLOW_FILE = os.environ.get("WORKFLOW_FILE", "build-apk.yml")

MAIN_KT_PATH = "app/src/main/java/dev/aimkit/MainActivity.kt"
MAIN_XML_PATH = "app/src/main/res/layout/activity_main.xml"

PRIMARY_MODEL = "qwen/qwen-2.5-coder-32b-instruct"
FALLBACK_MODEL = "cognitivecomputations/dolphin-mistral-24b-venice-edition:free"


def tg_send(chat_id, text):
    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json={"chat_id": chat_id, "text": text[:4000]},
        timeout=20,
    )


def call_openrouter(prompt):
    system_msg = (
        "Return ONLY valid JSON with keys 'kotlin' and 'xml'. "
        "Kotlin must use package dev.aimkit and AppCompatActivity. "
        "No markdown fences."
    )
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
    }
    for model in (PRIMARY_MODEL, FALLBACK_MODEL):
        try:
            res = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers=headers,
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_msg},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.2,
                },
                timeout=60,
            )
            if res.status_code == 200:
                raw = res.json()["choices"][0]["message"]["content"].strip()
                raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
                data = json.loads(raw)
                if "kotlin" in data and "xml" in data:
                    return data["kotlin"], data["xml"], model
        except Exception:
            continue
    raise RuntimeError("OpenRouter models failed or returned invalid JSON.")


def github_get_sha(path):
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{path}?ref={BRANCH}"
    headers = {"Authorization": f"Bearer {GITHUB_TOKEN}"}
    r = requests.get(url, headers=headers, timeout=20)
    return r.json().get("sha") if r.status_code == 200 else None


def github_put_file(path, content, message):
    url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    payload = {
        "message": message,
        "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        "branch": BRANCH,
    }
    sha = github_get_sha(path)
    if sha:
        payload["sha"] = sha
    r = requests.put(url, headers=headers, json=payload, timeout=30)
    r.raise_for_status()


def trigger_workflow():
    url = f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/{WORKFLOW_FILE}/dispatches"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    r = requests.post(url, headers=headers, json={"ref": BRANCH}, timeout=20)
    r.raise_for_status()


@app.get("/")
def health():
    return "OK", 200


@app.post("/webhook")
def webhook():
    data = request.get_json(silent=True) or {}
    msg = data.get("message") or data.get("edited_message")
    if not msg:
        return jsonify({"ok": True})

    chat_id = msg["chat"]["id"]
    text = (msg.get("text") or "").strip()

    if text in ("/start", "/help"):
        tg_send(chat_id, "App ka idea bhejo (jaise: Counter app with + and - buttons). Main Kotlin + XML update karke APK build trigger kar dunga.")
        return jsonify({"ok": True})

    if not text:
        return jsonify({"ok": True})

    tg_send(chat_id, "Code generate kar raha hoon...")
    try:
        kt_code, xml_code, model_used = call_openrouter(text)
        github_put_file(MAIN_KT_PATH, kt_code, f"bot: update MainActivity ({model_used})")
        github_put_file(MAIN_XML_PATH, xml_code, f"bot: update layout ({model_used})")
        trigger_workflow()
        tg_send(
            chat_id,
            f"Files update ho gayi ({model_used}) aur APK build start ho gaya!\n"
            f"Check: https://github.com/{GITHUB_REPO}/actions",
        )
    except Exception as e:
        tg_send(chat_id, f"Error: {e}")

    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
