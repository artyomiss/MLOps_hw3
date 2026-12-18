
import re

from pgvector.vector import Vector

from nimbus.agent.embeddings import embed_text, embed_texts
from nimbus.config import get_config
from nimbus.storage.database import connection


def split_chunks(text: str, size: int = 850, overlap: int = 120) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    if overlap >= size:
        raise ValueError("overlap must be smaller than size")

    chunks = []
    start = 0

    while start < len(text):
        end = min(start + size, len(text))
        chunks.append(text[start:end])
        if end == len(text):
            break
        start = end - overlap

    return chunks


def index_documents() -> int:
    with connection() as conn:
        docs = conn.execute(
            """
            SELECT document_id, version, text, scope, tenant_id
            FROM documents
            WHERE status = 'current'
            ORDER BY document_id, version
            """
        ).fetchall()

    inserted = 0

    for doc in docs:
        parts = split_chunks(doc["text"])
        vectors = [Vector(v) for v in embed_texts(parts)]

        with connection() as conn:
            for index, (part, vector) in enumerate(zip(parts, vectors)):
                conn.execute(
                    """
                    INSERT INTO chunks(
                        document_id, version, chunk_id, content,
                        scope, tenant_id, embedding
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT(document_id, version, chunk_id)
                    DO UPDATE SET
                        content = EXCLUDED.content,
                        scope = EXCLUDED.scope,
                        tenant_id = EXCLUDED.tenant_id,
                        embedding = EXCLUDED.embedding
                    """,
                    (
                        doc["document_id"],
                        doc["version"],
                        str(index),
                        part,
                        doc["scope"],
                        doc["tenant_id"],
                        vector,
                    ),
                )
                inserted += 1

    with connection() as conn:
        conn.execute(
            """
            DELETE FROM chunks c
            WHERE NOT EXISTS (
                SELECT 1
                FROM documents d
                WHERE d.document_id = c.document_id
                  AND d.version = c.version
                  AND d.status = 'current'
            )
            """
        )

    return inserted


def lexical_score(query: str, text: str) -> float:
    terms = set(re.findall(r"[\w-]+", query.lower()))
    if not terms:
        return 0.0
    words = set(re.findall(r"[\w-]+", text.lower()))
    return len(terms & words) / len(terms)


def search(
    query: str,
    user: dict,
    top_k: int | None = None,
    lexical_weight: float | None = None,
    min_score: float | None = None,
) -> list[dict]:
    config = get_config("baseline")["retrieval"]
    top_k = top_k or config["top_k"]
    lexical_weight = (
        config["lexical_weight"]
        if lexical_weight is None
        else lexical_weight
    )
    min_score = config["min_score"] if min_score is None else min_score

    vector = Vector(embed_text(query))

    # Access scope is enforced in SQL before any chunk is returned to the model.
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT
                c.document_id,
                c.version,
                c.chunk_id,
                c.content,
                1 - (c.embedding <=> %s) AS vector_score
            FROM chunks c
            JOIN documents d
              ON d.document_id = c.document_id
             AND d.version = c.version
            WHERE d.status = 'current'
              AND (
                    c.scope = 'public'
                 OR (
                        c.scope = 'tenant'
                    AND c.tenant_id = %s
                 )
                 OR (
                        c.scope = 'operator'
                    AND c.tenant_id = %s
                    AND %s = 'operator'
                 )
              )
            ORDER BY c.embedding <=> %s
            LIMIT %s
            """,
            (
                vector,
                user["tenant_id"],
                user["tenant_id"],
                user["role"],
                vector,
                max(top_k * 4, top_k),
            ),
        ).fetchall()

    results = []
    for row in rows:
        vector_score = float(row["vector_score"])
        if vector_score < min_score:
            continue

        lex = lexical_score(query, row["content"])
        score = (1 - lexical_weight) * vector_score + lexical_weight * lex

        results.append({
            "document_id": row["document_id"],
            "version": row["version"],
            "chunk_id": row["chunk_id"],
            "content": row["content"],
            "vector_score": vector_score,
            "lexical_score": lex,
            "score": score,
        })

    results.sort(key=lambda item: item["score"], reverse=True)
    return results[:top_k]
