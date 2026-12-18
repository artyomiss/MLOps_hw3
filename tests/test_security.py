
import pytest
from fastapi import HTTPException

from nimbus.security import authenticate_token


def test_alice_token_maps_to_aurora():
    user = authenticate_token("Bearer alice-dev-token")
    assert user == {
        "user_id": "alice",
        "tenant_id": "aurora",
        "role": "user",
    }


def test_boris_token_maps_to_borealis():
    user = authenticate_token("Bearer boris-dev-token")
    assert user["tenant_id"] == "borealis"


def test_invalid_token_rejected():
    with pytest.raises(HTTPException) as exc:
        authenticate_token("Bearer forged-token")
    assert exc.value.status_code == 401


def test_missing_token_rejected():
    with pytest.raises(HTTPException):
        authenticate_token(None)
