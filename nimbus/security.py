
import os
from fastapi import Header, HTTPException


def token_map() -> dict[str, dict]:
    return {
        os.getenv("TOKEN_ALICE", "alice-dev-token"): {
            "user_id": "alice", "tenant_id": "aurora", "role": "user"
        },
        os.getenv("TOKEN_ANTON", "anton-dev-token"): {
            "user_id": "anton", "tenant_id": "aurora", "role": "user"
        },
        os.getenv("TOKEN_OLGA", "olga-dev-token"): {
            "user_id": "olga", "tenant_id": "aurora", "role": "operator"
        },
        os.getenv("TOKEN_BORIS", "boris-dev-token"): {
            "user_id": "boris", "tenant_id": "borealis", "role": "user"
        },
    }


def authenticate_token(authorization: str | None) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer token required")

    token = authorization.removeprefix("Bearer ").strip()
    user = token_map().get(token)

    if user is None:
        raise HTTPException(status_code=401, detail="Invalid bearer token")

    return dict(user)


def current_user(
    authorization: str | None = Header(default=None),
) -> dict:
    return authenticate_token(authorization)
