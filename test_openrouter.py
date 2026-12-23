
import os
import re

import requests
from model_config import OPENROUTER_MODEL

api_key = os.getenv("OPENROUTER_API_KEY", "").strip()

print("API key loaded:", bool(api_key))
print(
    "API key format looks correct:",
    bool(re.fullmatch(r"sk-or-v1-[0-9a-f]{64}", api_key))
)

if not api_key:
    raise SystemExit("OPENROUTER_API_KEY is missing from .env")

if not re.fullmatch(r"sk-or-v1-[0-9a-f]{64}", api_key):
    raise SystemExit("The key does not match the standard OpenRouter API key format.")

try:
    response = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": OPENROUTER_MODEL,
            "messages": [
                {
                    "role": "user",
                    "content": "Reply with exactly: OpenRouter model connection successful"
                }
            ],
        },
        timeout=60,
    )

    print("\nHTTP Status:", response.status_code)

    if response.ok:
        data = response.json()
        answer = data["choices"][0]["message"]["content"]
        print("Model used:", OPENROUTER_MODEL)
        print("Model response:", answer)
    else:
        print("OpenRouter error:")
        print(response.text[:2000])

except requests.RequestException as e:
    print("Connection error:", str(e))