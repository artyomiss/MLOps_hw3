
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

targets = {
    "agent": "http://localhost:8000/health",
    "domain": "http://localhost:8001/health",
}

failed = False

for name, url in targets.items():
    try:
        response = httpx.get(url, timeout=5)
        response.raise_for_status()
        data = response.json()
        print(f"{name}: {data}")
        if data.get("status") != "ok":
            failed = True
    except Exception as exc:
        failed = True
        print(f"{name}: UNAVAILABLE: {exc}")

if not os.getenv("LLM_API_KEY"):
    print("LLM: NOT CONFIGURED (set LLM_API_KEY in .env)")
else:
    print("LLM: API key configured; provider availability is not verified by this check.")

sys.exit(1 if failed else 0)
