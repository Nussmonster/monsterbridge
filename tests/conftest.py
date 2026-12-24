from __future__ import annotations

import pytest

from tests.support import (
    ALGOD_DIR,
    VOI_ALGOD_DIR,
    _algod,
    dispenser_account,
    wait_for_network,
)


@pytest.fixture(scope="session")
def client():
    algod_client = _algod(ALGOD_DIR)
    wait_for_network(algod_client)
    return algod_client


@pytest.fixture(scope="session")
def voi_client():
    algod_client = _algod(VOI_ALGOD_DIR)
    wait_for_network(algod_client)
    return algod_client


@pytest.fixture(scope="session")
def dispenser(client):
    addr, sk = dispenser_account(ALGOD_DIR)
    return {"addr": addr, "sk": sk}


@pytest.fixture(scope="session")
def voi_dispenser(voi_client):
    addr, sk = dispenser_account(VOI_ALGOD_DIR)
    return {"addr": addr, "sk": sk}
