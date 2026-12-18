
import pytest


@pytest.fixture
def alice():
    return {
        "user_id": "alice",
        "tenant_id": "aurora",
        "role": "user",
    }


@pytest.fixture
def boris():
    return {
        "user_id": "boris",
        "tenant_id": "borealis",
        "role": "user",
    }
