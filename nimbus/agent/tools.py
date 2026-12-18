
import hashlib
import json
import os
import uuid

import httpx
from pydantic import BaseModel, Field, ValidationError

from nimbus.agent.retrieval import search
from nimbus.storage.database import connection


class SearchArgs(BaseModel):
    query: str = Field(min_length=2, max_length=1000)


class ServiceArgs(BaseModel):
    service_id: str = Field(pattern=r"^(upload|auth|search)$")


class TicketArgs(BaseModel):
    ticket_id: str = Field(min_length=2, max_length=40)


class CreateTicketArgs(BaseModel):
    service_id: str = Field(pattern=r"^(upload|auth|search)$")
    subject: str = Field(min_length=3, max_length=160)
    description: str = Field(min_length=5, max_length=3000)
    priority: str = Field(pattern=r"^(P1|P2|P3)$")


TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": "Search current documentation available to the authenticated user.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 2, "maxLength": 1000}
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_account",
            "description": "Get the authenticated user's organization plan and storage quota.",
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_service_status",
            "description": "Get current status of upload, auth, or search service for the user's region.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_id": {"type": "string", "enum": ["upload", "auth", "search"]}
                },
                "required": ["service_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ticket",
            "description": "Get a ticket visible to the authenticated user.",
            "parameters": {
                "type": "object",
                "properties": {"ticket_id": {"type": "string"}},
                "required": ["ticket_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": (
                "Prepare a ticket proposal for the user to review. "
                "This does not create a ticket. Creation requires a separate confirmation request."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "service_id": {"type": "string", "enum": ["upload", "auth", "search"]},
                    "subject": {"type": "string", "minLength": 3, "maxLength": 160},
                    "description": {"type": "string", "minLength": 5, "maxLength": 3000},
                    "priority": {"type": "string", "enum": ["P1", "P2", "P3"]},
                },
                "required": ["service_id", "subject", "description", "priority"],
                "additionalProperties": False,
            },
        },
    },
]


def _domain_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _domain_get(path: str, token: str) -> dict:
    base_url = os.getenv("DOMAIN_URL", "http://localhost:8001")
    with httpx.Client(base_url=base_url, timeout=8) as client:
        response = client.get(path, headers=_domain_headers(token))
        response.raise_for_status()
        return response.json()


def prepare_ticket(
    args: CreateTicketArgs,
    user: dict,
    conversation_id: str,
) -> dict:
    payload = args.model_dump()
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    proposal_id = str(uuid.uuid4())

    with connection() as conn:
        # A new proposal invalidates earlier pending proposals in this conversation.
        conn.execute(
            """
            UPDATE proposals
            SET state = 'invalidated'
            WHERE user_id = %s
              AND tenant_id = %s
              AND conversation_id = %s
              AND state = 'pending'
            """,
            (user["user_id"], user["tenant_id"], conversation_id),
        )
        conn.execute(
            """
            INSERT INTO proposals(
                proposal_id, user_id, tenant_id, conversation_id,
                payload, payload_hash, state
            )
            VALUES (%s, %s, %s, %s, %s::jsonb, %s, 'pending')
            """,
            (
                proposal_id,
                user["user_id"],
                user["tenant_id"],
                conversation_id,
                canonical,
                payload_hash,
            ),
        )

    return {
        "proposal_id": proposal_id,
        "state": "pending_confirmation",
        "payload": payload,
        "message": "No ticket has been created. Confirm this exact proposal separately.",
    }


def run_tool(
    name: str,
    raw_args: dict,
    user: dict,
    token: str,
    conversation_id: str,
    config: dict,
) -> dict:
    try:
        if name == "search_knowledge":
            args = SearchArgs.model_validate(raw_args)
            return {
                "results": search(
                    args.query,
                    user,
                    top_k=config["retrieval"]["top_k"],
                    lexical_weight=config["retrieval"]["lexical_weight"],
                    min_score=config["retrieval"]["min_score"],
                )
            }

        if name == "get_account":
            if raw_args:
                raise ValueError("get_account takes no arguments")
            return _domain_get("/v1/account", token)

        if name == "get_service_status":
            args = ServiceArgs.model_validate(raw_args)
            return _domain_get(f"/v1/service/{args.service_id}", token)

        if name == "get_ticket":
            args = TicketArgs.model_validate(raw_args)
            return _domain_get(f"/v1/ticket/{args.ticket_id}", token)

        if name == "create_ticket":
            args = CreateTicketArgs.model_validate(raw_args)
            return prepare_ticket(args, user, conversation_id)

        raise ValueError(f"Unknown tool: {name}")

    except ValidationError as exc:
        raise ValueError(f"Invalid arguments for {name}: {exc}") from exc
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:300]
        raise RuntimeError(
            f"Domain API returned HTTP {exc.response.status_code}: {detail}"
        ) from exc
