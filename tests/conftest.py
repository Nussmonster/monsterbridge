from __future__ import annotations

import pytest

from tests.support import _algod, dispenser_account, wait_for_network


@pytest.fixture(scope="session")
def client():
    algod_client = _algod()
    wait_for_network(algod_client)
    return algod_client


@pytest.fixture(scope="session")
def dispenser(client):
    addr, sk = dispenser_account()
    return {"addr": addr, "sk": sk}
