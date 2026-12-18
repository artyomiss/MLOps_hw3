
import argparse
import concurrent.futures
import json
import os
import statistics
import time
from pathlib import Path

import httpx

AGENT_URL = os.getenv("AGENT_URL", "http://localhost:8000")
TOKEN = os.getenv("TOKEN_ALICE", "alice-dev-token")

PROMPTS = [
    "Можно ли загрузить файл размером 800 МиБ на Team?",
    "Какой у организации текущий тариф и лимит хранилища?",
    "Каков текущий статус сервиса upload?",
]


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    index = round((len(ordered) - 1) * p)
    return ordered[index]


def one_request(index, preset):
    started = time.perf_counter()
    first_token = None
    request_id = None
    text_parts = []

    try:
        with httpx.stream(
            "POST",
            AGENT_URL + "/v1/chat/stream",
            json={
                "conversation_id": f"load-{preset}-{index}",
                "message": PROMPTS[index % len(PROMPTS)],
                "config": preset,
            },
            headers={"Authorization": f"Bearer {TOKEN}"},
            timeout=120,
        ) as response:
            response.raise_for_status()

            event_name = None
            for line in response.iter_lines():
                if line.startswith("event: "):
                    event_name = line[7:]
                elif line.startswith("data: "):
                    payload = json.loads(line[6:])

                    if event_name == "meta":
                        request_id = payload.get("request_id")

                    if event_name == "token":
                        if first_token is None:
                            first_token = (time.perf_counter() - started) * 1000
                        text_parts.append(payload.get("text", ""))

                    if event_name == "error":
                        raise RuntimeError(payload.get("message", "SSE error"))

        return {
            "ok": True,
            "request_id": request_id,
            "ttft_ms": first_token,
            "duration_ms": (time.perf_counter() - started) * 1000,
            "response_chars": len("".join(text_parts)),
        }

    except Exception as exc:
        return {
            "ok": False,
            "request_id": request_id,
            "ttft_ms": first_token,
            "duration_ms": (time.perf_counter() - started) * 1000,
            "error": str(exc)[:300],
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", choices=["baseline", "candidate"], default="baseline")
    parser.add_argument("--concurrency", type=int, choices=[1, 4, 8], default=4)
    parser.add_argument("--requests", type=int, default=30)
    args = parser.parse_args()

    started = time.perf_counter()

    with concurrent.futures.ThreadPoolExecutor(
        max_workers=args.concurrency
    ) as executor:
        rows = list(
            executor.map(
                lambda i: one_request(i, args.config),
                range(args.requests),
            )
        )

    wall_seconds = time.perf_counter() - started
    durations = [row["duration_ms"] for row in rows]
    ttfts = [row["ttft_ms"] for row in rows if row["ttft_ms"] is not None]
    successes = sum(row["ok"] for row in rows)

    output_dir = Path("results/load")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"{args.config}_c{args.concurrency}.jsonl"

    output_file.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )

    print(json.dumps({
        "config": args.config,
        "concurrency": args.concurrency,
        "requests": len(rows),
        "successes": successes,
        "errors": len(rows) - successes,
        "wall_seconds": round(wall_seconds, 3),
        "requests_per_second": round(successes / wall_seconds, 3) if wall_seconds else 0,
        "ttft_p50_ms": percentile(ttfts, 0.50),
        "ttft_p95_ms": percentile(ttfts, 0.95),
        "duration_p50_ms": percentile(durations, 0.50),
        "duration_p95_ms": percentile(durations, 0.95),
        "artifact": str(output_file),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
