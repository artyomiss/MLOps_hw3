
import json
from pathlib import Path

from nimbus.config import ROOT
from nimbus.seed import seed_state
from nimbus.storage.database import connection


def reset_state():
    fixture = json.loads(
        (ROOT / "data" / "service_state.json").read_text(encoding="utf-8")
    )
    initial_ids = [ticket["ticket_id"] for ticket in fixture["tickets"]]

    with connection() as conn:
        conn.execute(
            """
            TRUNCATE TABLE
                messages,
                conversations,
                memories,
                proposals,
                request_traces,
                idempotency
            RESTART IDENTITY CASCADE
            """
        )
        conn.execute(
            "DELETE FROM tickets WHERE NOT (ticket_id = ANY(%s))",
            (initial_ids,),
        )

    seed_state()
