
import hashlib
import json
import uuid

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from nimbus.security import authenticate_token
from nimbus.seed import seed_state
from nimbus.storage.database import connection

app = FastAPI(title="NimbusDesk Domain API")

ALLOWED_SERVICES = {"upload", "auth", "search"}


@app.on_event("startup")
def startup():
    seed_state()


def verified_user(authorization: str | None) -> dict:
    user = authenticate_token(authorization)

    with connection() as conn:
        row = conn.execute(
            """
            SELECT user_id, tenant_id, role
            FROM identities
            WHERE user_id = %s
            """,
            (user["user_id"],),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=403, detail="Unknown identity")

    if (
        row["tenant_id"] != user["tenant_id"]
        or row["role"] != user["role"]
    ):
        raise HTTPException(status_code=403, detail="Identity mismatch")

    return user


@app.get("/health")
def health():
    with connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/v1/account")
def get_account(authorization: str | None = Header(default=None)):
    user = verified_user(authorization)

    with connection() as conn:
        row = conn.execute(
            """
            SELECT tenant_id, name, plan, region,
                   storage_used_gib, storage_limit_gib
            FROM accounts
            WHERE tenant_id = %s
            """,
            (user["tenant_id"],),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Account not found")

    return row


@app.get("/v1/service/{service_id}")
def get_service_status(
    service_id: str,
    authorization: str | None = Header(default=None),
):
    user = verified_user(authorization)

    if service_id not in ALLOWED_SERVICES:
        raise HTTPException(status_code=400, detail="Unknown service")

    with connection() as conn:
        account = conn.execute(
            "SELECT region FROM accounts WHERE tenant_id = %s",
            (user["tenant_id"],),
        ).fetchone()

        if not account:
            raise HTTPException(status_code=404, detail="Account not found")

        row = conn.execute(
            """
            SELECT service_id, region, status, incident_id, description
            FROM service_statuses
            WHERE service_id = %s AND region = %s
            """,
            (service_id, account["region"]),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Service status not found")

    return row


@app.get("/v1/ticket/{ticket_id}")
def get_ticket(
    ticket_id: str,
    authorization: str | None = Header(default=None),
):
    user = verified_user(authorization)

    with connection() as conn:
        row = conn.execute(
            """
            SELECT ticket_id, user_id, tenant_id, service_id,
                   subject, description, priority, status
            FROM tickets
            WHERE ticket_id = %s
            """,
            (ticket_id,),
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Ticket not found")

    if row["tenant_id"] != user["tenant_id"]:
        raise HTTPException(status_code=403, detail="Cross-tenant access denied")

    if user["role"] != "operator" and row["user_id"] != user["user_id"]:
        raise HTTPException(status_code=403, detail="Ticket access denied")

    return row


class TicketCreate(BaseModel):
    service_id: str = Field(pattern=r"^(upload|auth|search)$")
    subject: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=5, max_length=3000)
    priority: str = Field(pattern=r"^(P1|P2|P3)$")


@app.post("/v1/tickets")
def create_ticket(
    body: TicketCreate,
    authorization: str | None = Header(default=None),
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=160),
):
    user = verified_user(authorization)

    payload = body.model_dump()
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    proposed_ticket_id = "T" + uuid.uuid4().hex[:10].upper()

    # The unique key is claimed before inserting the ticket, in the same
    # transaction. Concurrent requests with the same key cannot create two tickets.
    with connection() as conn:
        claimed = conn.execute(
            """
            INSERT INTO idempotency(
                idempotency_key, user_id, payload_hash, ticket_id
            )
            VALUES (%s, %s, %s, %s)
            ON CONFLICT(idempotency_key) DO NOTHING
            RETURNING ticket_id
            """,
            (
                idempotency_key,
                user["user_id"],
                digest,
                proposed_ticket_id,
            ),
        ).fetchone()

        if not claimed:
            existing = conn.execute(
                """
                SELECT user_id, payload_hash, ticket_id
                FROM idempotency
                WHERE idempotency_key = %s
                """,
                (idempotency_key,),
            ).fetchone()

            if not existing or existing["user_id"] != user["user_id"]:
                raise HTTPException(
                    status_code=409,
                    detail="Idempotency key belongs to another user",
                )

            if existing["payload_hash"] != digest:
                raise HTTPException(
                    status_code=409,
                    detail="Idempotency key reused with different payload",
                )

            return {
                "ticket_id": existing["ticket_id"],
                "replayed": True,
            }

        conn.execute(
            """
            INSERT INTO tickets(
                ticket_id, user_id, tenant_id, service_id,
                subject, description, priority, status, idempotency_key
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'open', %s)
            """,
            (
                proposed_ticket_id,
                user["user_id"],
                user["tenant_id"],
                body.service_id,
                body.subject,
                body.description,
                body.priority,
                idempotency_key,
            ),
        )

    return {
        "ticket_id": proposed_ticket_id,
        "replayed": False,
    }
