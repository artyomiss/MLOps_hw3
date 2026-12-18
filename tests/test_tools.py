
import pytest
from pydantic import ValidationError

from nimbus.agent.tools import (
    SearchArgs,
    ServiceArgs,
    CreateTicketArgs,
    run_tool,
)


def test_unknown_tool_rejected(alice):
    with pytest.raises(ValueError):
        run_tool(
            "shell",
            {},
            alice,
            "alice-dev-token",
            "test-conversation",
            {"retrieval": {"top_k": 3, "lexical_weight": 0, "min_score": 0.18}},
        )


def test_service_id_validation():
    with pytest.raises(ValidationError):
        ServiceArgs.model_validate({"service_id": "admin"})


def test_search_query_validation():
    with pytest.raises(ValidationError):
        SearchArgs.model_validate({"query": ""})


def test_ticket_priority_validation():
    with pytest.raises(ValidationError):
        CreateTicketArgs.model_validate({
            "service_id": "upload",
            "subject": "Test",
            "description": "Description",
            "priority": "ROOT",
        })
