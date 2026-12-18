
import uuid

from pgvector import Vector

from nimbus.agent.embeddings import embed_text
from nimbus.storage.database import connection


def remember(user: dict, fact: str, memory_id: str | None = None) -> str:
    memory_id = memory_id or str(uuid.uuid4())
    vector = Vector(embed_text(fact))

    with connection() as conn:
        existing = conn.execute(
            """
            SELECT memory_id
            FROM memories
            WHERE memory_id = %s
              AND user_id = %s
              AND tenant_id = %s
            """,
            (memory_id, user["user_id"], user["tenant_id"]),
        ).fetchone()

        if existing:
            conn.execute(
                """
                UPDATE memories
                SET fact = %s,
                    version = version + 1,
                    deleted_at = NULL,
                    embedding = %s,
                    updated_at = now()
                WHERE memory_id = %s
                  AND user_id = %s
                  AND tenant_id = %s
                """,
                (
                    fact,
                    vector,
                    memory_id,
                    user["user_id"],
                    user["tenant_id"],
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO memories(
                    memory_id, user_id, tenant_id,
                    fact, version, embedding
                )
                VALUES (%s, %s, %s, %s, 1, %s)
                """,
                (
                    memory_id,
                    user["user_id"],
                    user["tenant_id"],
                    fact,
                    vector,
                ),
            )

    return memory_id


def update_memory(user: dict, memory_id: str, fact: str) -> None:
    vector = Vector(embed_text(fact))

    with connection() as conn:
        row = conn.execute(
            """
            UPDATE memories
            SET fact = %s,
                version = version + 1,
                embedding = %s,
                updated_at = now()
            WHERE memory_id = %s
              AND user_id = %s
              AND tenant_id = %s
              AND deleted_at IS NULL
            RETURNING memory_id
            """,
            (
                fact,
                vector,
                memory_id,
                user["user_id"],
                user["tenant_id"],
            ),
        ).fetchone()

    if not row:
        raise LookupError("Memory not found")


def delete_memory(user: dict, memory_id: str) -> None:
    with connection() as conn:
        row = conn.execute(
            """
            UPDATE memories
            SET deleted_at = now(),
                version = version + 1,
                updated_at = now()
            WHERE memory_id = %s
              AND user_id = %s
              AND tenant_id = %s
              AND deleted_at IS NULL
            RETURNING memory_id
            """,
            (memory_id, user["user_id"], user["tenant_id"]),
        ).fetchone()

    if not row:
        raise LookupError("Memory not found")


def relevant_memory(user: dict, query: str, top_k: int = 4) -> list[dict]:
    vector = Vector(embed_text(query))

    with connection() as conn:
        rows = conn.execute(
            """
            SELECT memory_id, fact, version,
                   1 - (embedding <=> %s) AS score
            FROM memories
            WHERE user_id = %s
              AND tenant_id = %s
              AND deleted_at IS NULL
            ORDER BY embedding <=> %s
            LIMIT %s
            """,
            (
                vector,
                user["user_id"],
                user["tenant_id"],
                vector,
                top_k,
            ),
        ).fetchall()

    return [
        {
            "memory_id": row["memory_id"],
            "fact": row["fact"],
            "version": row["version"],
            "score": float(row["score"]),
        }
        for row in rows
    ]
