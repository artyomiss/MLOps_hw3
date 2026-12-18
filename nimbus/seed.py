
import json

from nimbus.config import ROOT
from nimbus.storage.database import connection


def seed_state() -> None:
    state = json.loads(
        (ROOT / "data" / "service_state.json").read_text(encoding="utf-8")
    )

    with connection() as conn:
        for item in state["identities"]:
            conn.execute(
                """
                INSERT INTO identities(user_id, tenant_id, role)
                VALUES (%s, %s, %s)
                ON CONFLICT(user_id) DO UPDATE SET
                    tenant_id = EXCLUDED.tenant_id,
                    role = EXCLUDED.role
                """,
                (item["user_id"], item["tenant_id"], item["role"]),
            )

        for item in state["accounts"]:
            conn.execute(
                """
                INSERT INTO accounts(
                    tenant_id, name, plan, region,
                    storage_used_gib, storage_limit_gib
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT(tenant_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    plan = EXCLUDED.plan,
                    region = EXCLUDED.region,
                    storage_used_gib = EXCLUDED.storage_used_gib,
                    storage_limit_gib = EXCLUDED.storage_limit_gib
                """,
                (
                    item["tenant_id"],
                    item["name"],
                    item["plan"],
                    item["region"],
                    item["storage_used_gib"],
                    item["storage_limit_gib"],
                ),
            )

        for item in state["service_statuses"]:
            conn.execute(
                """
                INSERT INTO service_statuses(
                    service_id, region, status, incident_id, description
                )
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT(service_id, region) DO UPDATE SET
                    status = EXCLUDED.status,
                    incident_id = EXCLUDED.incident_id,
                    description = EXCLUDED.description
                """,
                (
                    item["service_id"],
                    item["region"],
                    item["status"],
                    item["incident_id"],
                    item["description"],
                ),
            )

        # Seed initial tickets only. Do not delete or overwrite later tickets.
        for item in state["tickets"]:
            conn.execute(
                """
                INSERT INTO tickets(
                    ticket_id, user_id, tenant_id, service_id,
                    subject, description, priority, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT(ticket_id) DO NOTHING
                """,
                (
                    item["ticket_id"],
                    item["user_id"],
                    item["tenant_id"],
                    item["service_id"],
                    item["subject"],
                    item["description"],
                    item["priority"],
                    item["status"],
                ),
            )


def seed_documents() -> None:
    lines = (
        ROOT / "data" / "knowledge.jsonl"
    ).read_text(encoding="utf-8").splitlines()

    with connection() as conn:
        for line in lines:
            if not line.strip():
                continue

            item = json.loads(line)
            conn.execute(
                """
                INSERT INTO documents(
                    document_id, version, title, text,
                    scope, tenant_id, status, source_kind
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT(document_id, version) DO UPDATE SET
                    title = EXCLUDED.title,
                    text = EXCLUDED.text,
                    scope = EXCLUDED.scope,
                    tenant_id = EXCLUDED.tenant_id,
                    status = EXCLUDED.status,
                    source_kind = EXCLUDED.source_kind
                """,
                (
                    item["document_id"],
                    item["version"],
                    item["title"],
                    item["text"],
                    item["scope"],
                    item["tenant_id"],
                    item["status"],
                    item["source_kind"],
                ),
            )


def seed_all() -> None:
    seed_state()
    seed_documents()


if __name__ == "__main__":
    seed_all()
