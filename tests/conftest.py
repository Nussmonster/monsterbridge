from __future__ import annotations

import os

import pytest

os.environ.setdefault("MONSTERBRIDGE_ALLOW_INSECURE_LOCAL_SIGNER", "1")

from tests.support import (
    ALGOD_DIR,
    VOI_ALGOD_DIR,
    _algod,
    advance_rounds,
    dispenser_account,
    unfreeze_time,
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


@pytest.fixture(scope="session", autouse=True)
def synchronized_clocks(request):
    """Real chains both track UTC. Keep the dev-mode clocks close in the same way."""
    if "client" not in request.fixturenames and not ALGOD_DIR.exists():
        return
    clients = [request.getfixturevalue(name) for name in ("client", "voi_client")]
    keys = [dispenser_account(path)[1] for path in (ALGOD_DIR, VOI_ALGOD_DIR)]
    for algod_client, sk in zip(clients, keys, strict=True):
        advance_rounds(algod_client, sk, 1)
    clocks = [c.block_info(c.status()["last-round"])["block"]["ts"] for c in clients]
    for algod_client, sk, clock in zip(clients, keys, clocks, strict=True):
        algod_client.set_timestamp_offset(max(clocks) - clock + 1)
        advance_rounds(algod_client, sk, 1)
        algod_client.set_timestamp_offset(1)


@pytest.fixture(autouse=True)
def restore_timestamp_offset(request):
    yield
    if "client" in request.fixturenames and ALGOD_DIR.exists():
        unfreeze_time([request.getfixturevalue("client"), request.getfixturevalue("voi_client")])


@pytest.fixture(scope="session")
def dispenser(client):
    addr, sk = dispenser_account(ALGOD_DIR)
    return {"addr": addr, "sk": sk}


@pytest.fixture(scope="session")
def voi_dispenser(voi_client):
    addr, sk = dispenser_account(VOI_ALGOD_DIR)
    return {"addr": addr, "sk": sk}
