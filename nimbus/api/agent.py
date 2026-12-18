
import asyncio
import json
import os
import time
import uuid
from collections import defaultdict

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from nimbus.agent.engine import build_messages, run_tool_loop
from nimbus.agent.llm import LLM
from nimbus.agent.memory import remember, update_memory, delete_memory
from nimbus.config import get_config
from nimbus.security import authenticate_token
from nimbus.seed import seed_documents
from nimbus.agent.retrieval import index_documents
from nimbus.storage.database import connection, close_pool

app = FastAPI(title="NimbusDesk Agent API")

# Local guard gives a fast conflict response in one worker. The database
# ownership check remains authoritative across workers.
conversation_locks = defaultdict(asyncio.Lock)


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=12000)
    config: str = "baseline"


class MemoryRequest(BaseModel):
    fact: str = Field(min_length=1, max_length=2000)
    memory_id: str | None = None


def get_user(authorization: str | None) -> tuple[dict, str]:
    user = authenticate_token(authorization)
    return user, authorization.removeprefix("Bearer ").strip()


def get_conversation(user: dict, conversation_id: str | None) -> str:
    cid = conversation_id or str(uuid.uuid4())

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO conversations(conversation_id, user_id, tenant_id)
            VALUES (%s, %s, %s)
            ON CONFLICT(conversation_id) DO NOTHING
            """,
            (cid, user["user_id"], user["tenant_id"]),
        )

        row = conn.execute(
            """
            SELECT user_id, tenant_id
            FROM conversations
            WHERE conversation_id = %s
            """,
            (cid,),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Conversation not found")

    if (
        row["user_id"] != user["user_id"]
        or row["tenant_id"] != user["tenant_id"]
    ):
        raise HTTPException(status_code=403, detail="Conversation access denied")

    return cid


@app.on_event("startup")
def startup():
    seed_documents()
    index_documents()


@app.on_event("shutdown")
def shutdown():
    close_pool()


@app.get("/health")
def health():
    with connection() as conn:
        conn.execute("SELECT 1")

    llm_available = False
    llm_error = None

    if os.getenv("LLM_API_KEY"):
        try:
            # Do not spend tokens during health check.
            LLM()
            llm_available = True
        except Exception as exc:
            llm_error = str(exc)[:200]

    return {
        "status": "ok",
        "database": "ok",
        "llm_configured": bool(os.getenv("LLM_API_KEY")),
        "llm_client_initialized": llm_available,
        "llm_error": llm_error,
    }


@app.post("/v1/memory")
def create_memory(
    body: MemoryRequest,
    authorization: str | None = Header(default=None),
):
    user, _ = get_user(authorization)
    memory_id = remember(user, body.fact, body.memory_id)
    return {"memory_id": memory_id, "version": 1}


@app.patch("/v1/memory/{memory_id}")
def patch_memory(
    memory_id: str,
    body: MemoryRequest,
    authorization: str | None = Header(default=None),
):
    user, _ = get_user(authorization)
    try:
        update_memory(user, memory_id, body.fact)
    except LookupError:
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"updated": True, "memory_id": memory_id}


@app.delete("/v1/memory/{memory_id}")
def remove_memory(
    memory_id: str,
    authorization: str | None = Header(default=None),
):
    user, _ = get_user(authorization)
    try:
        delete_memory(user, memory_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"deleted": True, "memory_id": memory_id}


@app.post("/v1/chat/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    authorization: str | None = Header(default=None),
):
    user, token = get_user(authorization)

    try:
        config = get_config(body.config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    conversation_id = get_conversation(user, body.conversation_id)
    lock = conversation_locks[conversation_id]

    if lock.locked():
        raise HTTPException(
            status_code=409,
            detail="Another request is already running in this conversation",
        )

    await lock.acquire()

    request_id = str(uuid.uuid4())
    started = time.perf_counter()

    async def event_stream():
        answer = ""
        trace = []
        ttft_ms = None
        state = "running"

        # await lock.acquire()
        try:
            yield _sse("meta", {
                "request_id": request_id,
                "conversation_id": conversation_id,
                "config": body.config,
                "state": "running",
            })

            with connection() as conn:
                conn.execute(
                    """
                    INSERT INTO request_traces(
                        request_id, user_id, conversation_id,
                        config_version, state
                    )
                    VALUES (%s, %s, %s, %s, 'running')
                    """,
                    (request_id, user["user_id"], conversation_id, body.config),
                )

                history_rows = conn.execute(
                    """
                    SELECT role, content
                    FROM messages
                    WHERE conversation_id = %s AND complete = TRUE
                    ORDER BY id DESC
                    LIMIT %s
                    """,
                    (
                        conversation_id,
                        config["agent"]["max_history_messages"],
                    ),
                ).fetchall()

                conn.execute(
                    """
                    INSERT INTO messages(conversation_id, role, content, complete)
                    VALUES (%s, 'user', %s, TRUE)
                    """,
                    (conversation_id, body.message),
                )

            history = [
                {"role": row["role"], "content": row["content"]}
                for row in reversed(history_rows)
            ]

            # Embedding and tool loop are synchronous; isolate them from the
            # event loop so other conversations can continue.
            messages, retrieval_trace = await asyncio.to_thread(
                build_messages,
                user,
                conversation_id,
                body.message,
                history,
                config,
            )
            trace.extend(retrieval_trace)

            messages, tool_trace = await asyncio.to_thread(
                run_tool_loop,
                messages,
                user,
                token,
                conversation_id,
                config,
            )
            trace.extend(tool_trace)

            if await request.is_disconnected():
                state = "cancelled"
                raise asyncio.CancelledError()

            client = AsyncOpenAI(
                api_key=os.environ["LLM_API_KEY"],
                base_url=os.getenv("LLM_BASE_URL", "https://api.deepseek.com"),
                timeout=config["llm"]["timeout_seconds"],
                max_retries=2,
            )

            stream = await client.chat.completions.create(
                model=os.getenv("LLM_MODEL", "deepseek-chat"),
                messages=messages,
                temperature=config["llm"]["temperature"],
                max_tokens=config["llm"]["max_output_tokens"],
                stream=True,
            )

            async for chunk in stream:
                if await request.is_disconnected():
                    state = "cancelled"
                    break

                if not chunk.choices:
                    continue

                text = chunk.choices[0].delta.content or ""
                if not text:
                    continue

                if ttft_ms is None:
                    ttft_ms = (time.perf_counter() - started) * 1000

                answer += text
                yield _sse("token", {"text": text})

            if state == "cancelled":
                raise asyncio.CancelledError()

            with connection() as conn:
                conn.execute(
                    """
                    INSERT INTO messages(conversation_id, role, content, complete)
                    VALUES (%s, 'assistant', %s, TRUE)
                    """,
                    (conversation_id, answer),
                )

                conn.execute(
                    """
                    UPDATE request_traces
                    SET state = 'completed',
                        ended_at = now(),
                        ttft_ms = %s,
                        duration_ms = %s,
                        events = %s::jsonb
                    WHERE request_id = %s
                    """,
                    (
                        ttft_ms,
                        (time.perf_counter() - started) * 1000,
                        json.dumps(trace, ensure_ascii=False),
                        request_id,
                    ),
                )

            state = "completed"
            yield _sse("done", {
                "request_id": request_id,
                "state": state,
            })

        except asyncio.CancelledError:
            state = "cancelled"
            with connection() as conn:
                conn.execute(
                    """
                    UPDATE request_traces
                    SET state = 'cancelled',
                        ended_at = now(),
                        duration_ms = %s,
                        events = %s::jsonb
                    WHERE request_id = %s
                    """,
                    (
                        (time.perf_counter() - started) * 1000,
                        json.dumps(trace, ensure_ascii=False),
                        request_id,
                    ),
                )
            raise

        except Exception as exc:
            state = "failed"
            trace.append({"type": "error", "message": str(exc)[:300]})

            with connection() as conn:
                conn.execute(
                    """
                    UPDATE request_traces
                    SET state = 'failed',
                        ended_at = now(),
                        duration_ms = %s,
                        events = %s::jsonb
                    WHERE request_id = %s
                    """,
                    (
                        (time.perf_counter() - started) * 1000,
                        json.dumps(trace, ensure_ascii=False),
                        request_id,
                    ),
                )

            yield _sse("error", {
                "request_id": request_id,
                "state": "failed",
                "message": "Request failed. Inspect request trace.",
            })

        finally:
            lock.release()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/v1/proposals/{proposal_id}/confirm")
def confirm_proposal(
    proposal_id: str,
    authorization: str | None = Header(default=None),
):
    user, token = get_user(authorization)

    # Lock proposal row to serialize concurrent confirmation requests.
    with connection() as conn:
        proposal = conn.execute(
            """
            SELECT proposal_id, payload, payload_hash, state, ticket_id
            FROM proposals
            WHERE proposal_id = %s
              AND user_id = %s
              AND tenant_id = %s
            FOR UPDATE
            """,
            (proposal_id, user["user_id"], user["tenant_id"]),
        ).fetchone()

        if not proposal:
            raise HTTPException(status_code=404, detail="Proposal not found")

        if proposal["state"] == "invalidated":
            raise HTTPException(status_code=409, detail="Proposal was changed")

        if proposal["state"] == "confirmed":
            return {
                "ticket_id": proposal["ticket_id"],
                "replayed": True,
            }

        payload = proposal["payload"]

        # Keep the transaction open while Domain API claims its idempotency key.
        # The stable key is derived from the proposal ID.
        import httpx

        base_url = os.getenv("DOMAIN_URL", "http://localhost:8001")
        response = httpx.post(
            base_url + "/v1/tickets",
            json=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Idempotency-Key": "proposal-" + proposal_id,
            },
            timeout=12,
        )

        if response.status_code >= 400:
            raise HTTPException(
                status_code=response.status_code,
                detail=response.text[:300],
            )

        result = response.json()

        conn.execute(
            """
            UPDATE proposals
            SET state = 'confirmed',
                ticket_id = %s,
                confirmed_at = now()
            WHERE proposal_id = %s
            """,
            (result["ticket_id"], proposal_id),
        )

    return result


def _sse(event: str, data: dict) -> str:
    return (
        f"event: {event}\n"
        f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
    )
