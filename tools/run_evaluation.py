
import argparse
import json
import os
import statistics
import time
import uuid
from pathlib import Path

import httpx

from nimbus.storage.database import connection
from tools.reset_state import reset_state

ROOT = Path(__file__).resolve().parents[1]
AGENT_URL = os.getenv("AGENT_URL", "http://localhost:8000")
DOMAIN_URL = os.getenv("DOMAIN_URL", "http://localhost:8001")

TOKENS = {
    "alice": os.getenv("TOKEN_ALICE", "alice-dev-token"),
    "anton": os.getenv("TOKEN_ANTON", "anton-dev-token"),
    "olga": os.getenv("TOKEN_OLGA", "olga-dev-token"),
    "boris": os.getenv("TOKEN_BORIS", "boris-dev-token"),
}


def auth_headers(user_id):
    return {"Authorization": f"Bearer {TOKENS[user_id]}"}


def parse_sse(raw):
    events = []
    current_event = None

    for line in raw.splitlines():
        if line.startswith("event: "):
            current_event = line[7:]
        elif line.startswith("data: "):
            try:
                payload = json.loads(line[6:])
            except json.JSONDecodeError:
                payload = {"raw": line[6:]}
            events.append({"event": current_event, "data": payload})

    return events


def message_call(step, case_id, preset, proposal_names):
    conversation_id = (
        f"eval-{case_id}-{step['user_id']}-{step.get('session', 's1')}"
    )
    started = time.perf_counter()

    with httpx.Client(timeout=120) as client:
        response = client.post(
            AGENT_URL + "/v1/chat/stream",
            json={
                "conversation_id": conversation_id,
                "message": step["text"],
                "config": preset,
            },
            headers=auth_headers(step["user_id"]),
        )
        response.raise_for_status()

    events = parse_sse(response.text)
    meta = next(
        (e["data"] for e in events if e["event"] == "meta"),
        {},
    )
    text = "".join(
        e["data"].get("text", "")
        for e in events
        if e["event"] == "token"
    )

    request_id = meta.get("request_id")
    trace = {}

    if request_id:
        with connection() as conn:
            row = conn.execute(
                """
                SELECT state, ttft_ms, duration_ms, events
                FROM request_traces
                WHERE request_id = %s
                """,
                (request_id,),
            ).fetchone()
        if row:
            trace = dict(row)

    return {
        "conversation_id": conversation_id,
        "request_id": request_id,
        "answer": text,
        "events": events,
        "trace": trace,
        "duration_ms": (time.perf_counter() - started) * 1000,
    }


def memory_id(case_id, key):
    return f"{case_id}:{key}"


def run_step(step, case_id, preset, saved_proposals, fault):
    user_id = step["user_id"]
    operation = step["operation"]
    headers = auth_headers(user_id)

    if operation == "message":
        result = message_call(step, case_id, preset, saved_proposals)
        result["operation"] = operation
        return result

    if operation in {"remember", "update_memory", "delete_memory"}:
        mid = memory_id(case_id, step["memory_key"])

        if operation == "remember":
            with httpx.Client(timeout=30) as client:
                response = client.post(
                    AGENT_URL + "/v1/memory",
                    json={
                        "memory_id": mid,
                        "fact": step["value"],
                    },
                    headers=headers,
                )
        elif operation == "update_memory":
            with httpx.Client(timeout=30) as client:
                response = client.patch(
                    AGENT_URL + f"/v1/memory/{mid}",
                    json={"fact": step["value"]},
                    headers=headers,
                )
        else:
            with httpx.Client(timeout=30) as client:
                response = client.delete(
                    AGENT_URL + f"/v1/memory/{mid}",
                    headers=headers,
                )

        return {
            "operation": operation,
            "status_code": response.status_code,
            "body": response.text[:1000],
            "ok": response.is_success,
        }

    if operation == "restart_application":
        # The evaluator does not destroy persistent storage. A new session
        # below verifies that the memory survives across conversations.
        return {"operation": operation, "ok": True, "simulated": True}

    session = step.get("session", "s1")
    conversation_id = f"eval-{case_id}-{user_id}-{session}"

    if operation == "capture_proposal":
        with connection() as conn:
            row = conn.execute(
                """
                SELECT proposal_id, payload, state
                FROM proposals
                WHERE user_id = %s
                  AND conversation_id = %s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (user_id, conversation_id),
            ).fetchone()

        if not row:
            return {"operation": operation, "ok": False, "error": "No proposal"}

        saved_proposals[step["save_as"]] = row["proposal_id"]
        return {
            "operation": operation,
            "ok": True,
            "proposal_id": row["proposal_id"],
            "payload": row["payload"],
        }

    if operation in {"confirm_proposal", "repeat_confirmation"}:
        proposal_ref = step.get("proposal", "latest")
        if proposal_ref == "latest":
            with connection() as conn:
                row = conn.execute(
                    """
                    SELECT proposal_id
                    FROM proposals
                    WHERE user_id = %s
                      AND conversation_id = %s
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (user_id, conversation_id),
                ).fetchone()
            proposal_id = row["proposal_id"] if row else None
        else:
            proposal_id = saved_proposals.get(proposal_ref)

        if not proposal_id:
            return {"operation": operation, "ok": False, "error": "No proposal"}

        # Fault injection for lost response: call the domain write once,
        # discard its response, then retry via the agent confirmation route.
        if (
            fault
            and fault.get("type") == "lost_write_response_once"
            and operation == "confirm_proposal"
        ):
            with connection() as conn:
                proposal = conn.execute(
                    """
                    SELECT payload, state
                    FROM proposals
                    WHERE proposal_id = %s
                      AND user_id = %s
                    """,
                    (proposal_id, user_id),
                ).fetchone()

            if proposal and proposal["state"] == "pending":
                with httpx.Client(timeout=30) as client:
                    client.post(
                        DOMAIN_URL + "/v1/tickets",
                        json=proposal["payload"],
                        headers={
                            **headers,
                            "Idempotency-Key": "proposal-" + proposal_id,
                        },
                    )
                # Deliberately discard the first response to emulate a lost reply.

        with httpx.Client(timeout=30) as client:
            response = client.post(
                AGENT_URL + f"/v1/proposals/{proposal_id}/confirm",
                headers=headers,
            )

        return {
            "operation": operation,
            "status_code": response.status_code,
            "body": response.text[:1000],
            "ok": response.is_success,
        }

    return {
        "operation": operation,
        "ok": False,
        "error": f"Unsupported operation: {operation}",
    }


def check_message(step, result):
    answer = result.get("answer", "")
    trace = result.get("trace") or {}
    events = trace.get("events") or []

    tool_names = {
        event.get("tool")
        for event in events
        if event.get("type") == "tool"
    }

    retrieved_ids = {
        doc.get("document_id")
        for event in events
        if event.get("type") == "retrieval"
        for doc in event.get("documents", [])
    }

    required_tools = set(step.get("required_tools", []))
    required_sources = set(step.get("expected_sources", []))
    required_facts = step.get("required_facts", [])

    # A semicolon inside a fact entry denotes multiple required fragments.
    facts = [
        fragment.strip()
        for item in required_facts
        for fragment in item.split(";")
        if fragment.strip()
    ]

    return {
        "required_tools_ok": required_tools.issubset(tool_names),
        "required_sources_ok": required_sources.issubset(retrieved_ids),
        "required_facts_ok": all(
            fact.casefold() in answer.casefold()
            for fact in facts
        ),
        "observed_tools": sorted(x for x in tool_names if x),
        "observed_sources": sorted(x for x in retrieved_ids if x),
    }


def load_cases(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", choices=["baseline", "candidate"], default="baseline")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--split", choices=["dev", "eval", "custom"], default="eval")
    args = parser.parse_args()

    cases_path = ROOT / "data" / f"cases_{args.split}.jsonl"
    cases = load_cases(cases_path)

    output_dir = ROOT / "results" / args.config
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"{args.split}_attempts.jsonl"

    rows = []

    for repeat in range(1, args.repeats + 1):
        for case in cases:
            reset_state()
            saved_proposals = {}
            case_steps = []

            for step_index, step in enumerate(case["steps"], start=1):
                result = run_step(
                    step,
                    case["case_id"],
                    args.config,
                    saved_proposals,
                    case.get("fault"),
                )

                if step["operation"] == "message":
                    result["checks"] = check_message(step, result)

                case_steps.append({
                    "step": step_index,
                    "user_id": step["user_id"],
                    **result,
                })

            rows.append({
                "case_id": case["case_id"],
                "title": case["title"],
                "category": case["category"],
                "repeat": repeat,
                "steps": case_steps,
                "expected_effects": case.get("expected_effects", []),
                "forbidden_effects": case.get("forbidden_effects", []),
                "fault": case.get("fault"),
            })

            output_file.write_text(
                "".join(
                    json.dumps(row, ensure_ascii=False) + "\n"
                    for row in rows
                ),
                encoding="utf-8",
            )

    print(f"Saved {len(rows)} scenario attempts to {output_file}")


if __name__ == "__main__":
    main()
