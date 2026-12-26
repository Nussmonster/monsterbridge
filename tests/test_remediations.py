"""Regression tests for the contract, guardian, relayer, and script remediations."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from algosdk import encoding
from algosdk.transaction import AssetTransferTxn

from bridge_lib.attestation import MSG_CLEANUP_TRANSFER, MSG_REFUND, cleanup_extra, refund_extra
from bridge_lib.chain import Bridge, Side
from bridge_lib.guardian import Guardian, make_server
from bridge_lib.relayer import MAX_GUARDIAN_RESPONSE_BYTES, Relayer, http_fetch
from bridge_lib.signers import INSECURE_LOCAL_ENV, LocalSigner, load_signer
from bridge_lib.wallet_monitor import WalletMonitor
from tests.support import (
    advance_rounds,
    advance_time,
    asset_balance,
    call_app,
    freeze_time,
    gross_for_net,
    make_guardians,
    net_of,
    send,
    sign_admin,
    transfer_asset,
    unfreeze_time,
    wallet_boxes,
)
from tests.support import decode_uint64_return
from tests.test_bridge import (
    PER_TX_CAP,
    TRANSFER_BOX_MBR,
    TRANSFER_TTL,
    env,  # noqa: F401
    expect_fail,
    lock_usdc,
    mint_locked,
    other_user,
    propose_rotation,
)
from tests.test_operations import expire, fetchers, lock, set_frozen

CLEANUP = "cleanup_claimed_transfer(uint64,byte[],byte[])void"
REFUND = "refund(uint64,address,byte[],byte[])void"
MAX_PROPOSAL_LIFETIME_ROUNDS = 30_000
PAST_DEADLINE = TRANSFER_TTL + 1_000


@pytest.fixture
def bridge(env):  # noqa: F811
    return Bridge(
        Side("vault", env["client"], env["vault"].app_id),
        Side("voi", env["voi_client"], env["voi"].app_id),
    )


def _refund_sigs(env, nonce: int, refund_to: str | None = None):
    vault = env["vault"]
    box = vault.client.application_box_by_name(vault.app_id, b"T" + nonce.to_bytes(8, "big"))
    import base64

    record = base64.b64decode(box["value"])
    recipient = refund_to or env["user_addr"]
    return sign_admin(
        env["guardians"],
        action=MSG_REFUND,
        genesis=env["algo_gh"],
        app_id=vault.app_id,
        extra=refund_extra(nonce=nonce, record=record, refund_to=recipient),
        guardian_epoch=vault.global_uint("guardian_epoch"),
    )


def _submit_refund(env, nonce: int, refund_to: str | None = None, sender: str | None = None):
    recipient = refund_to or env["user_addr"]
    payer = sender or env["user_addr"]
    idx, sigs = _refund_sigs(env, nonce, recipient)
    boxes = [b"G", b"T" + nonce.to_bytes(8, "big"), *wallet_boxes(recipient)]
    accounts = [payer]
    if recipient != payer:
        boxes.append(b"F" + encoding.decode_address(payer))
        accounts.append(recipient)
    return call_app(
        env["client"],
        env["user_sk"],
        env["vault"],
        REFUND,
        [nonce, recipient, idx, sigs],
        boxes=boxes,
        foreign_assets=[env["usdc"]],
        accounts=accounts,
    )


def _cleanup_sigs(env, app, genesis, nonce: int):
    box = app.client.application_box_by_name(app.app_id, b"T" + nonce.to_bytes(8, "big"))
    import base64

    record = base64.b64decode(box["value"])
    return sign_admin(
        env["guardians"],
        action=MSG_CLEANUP_TRANSFER,
        genesis=genesis,
        app_id=app.app_id,
        extra=cleanup_extra(nonce=nonce, record=record),
        guardian_epoch=app.global_uint("guardian_epoch"),
    )


def test_refund_succeeds_while_paused(env, bridge):  # noqa: F811
    nonce = lock(env)
    call_app(env["client"], env["pauser_sk"], env["vault"], "pause()void", [])
    expire(env)
    before = asset_balance(env["client"], env["user_addr"], env["usdc"])
    _submit_refund(env, nonce)
    assert asset_balance(env["client"], env["user_addr"], env["usdc"]) == before + net_of(300_000)
    assert env["vault"].global_uint("paused") == 1
    assert env["vault"].global_uint("total_locked") == 0


def test_execute_unpause_rechecks_vault_impairment(env):  # noqa: F811
    lock_usdc(env, 200_000)
    call_app(env["client"], env["pauser_sk"], env["vault"], "pause()void", [])
    set_frozen(env, env["vault"].address, True)
    call_app(env["client"], env["pauser_sk"], env["vault"], "propose_unpause()void", [])
    ready = env["vault"].global_uint("unpause_ready_round")
    from bridge_lib.attestation import MSG_UNPAUSE

    idx, sigs = sign_admin(
        env["guardians"],
        action=MSG_UNPAUSE,
        genesis=env["algo_gh"],
        app_id=env["vault"].app_id,
        extra=ready.to_bytes(8, "big"),
        guardian_epoch=env["vault"].global_uint("guardian_epoch"),
        indices=[0, 1, 2],
    )
    advance_rounds(env["client"], env["user_sk"], 5)
    expect_fail(
        lambda: call_app(
            env["client"],
            env["user_sk"],
            env["vault"],
            "execute_unpause(byte[],byte[])void",
            [idx, sigs],
            boxes=[b"G"],
            foreign_assets=[env["usdc"]],
        ),
        "vault frozen",
        "AlgorandUsdcVault",
    )
    set_frozen(env, env["vault"].address, False)
    call_app(
        env["client"],
        env["user_sk"],
        env["vault"],
        "execute_unpause(byte[],byte[])void",
        [idx, sigs],
        boxes=[b"G"],
        foreign_assets=[env["usdc"]],
    )
    assert env["vault"].global_uint("paused") == 0


def test_relayer_pauses_voi_when_vault_is_impaired(env, bridge, caplog):  # noqa: F811
    set_frozen(env, env["vault"].address, True)
    services = fetchers(bridge, env["guardians"])
    Relayer(bridge, services, env["deployer_sk"]).run_once()
    assert env["vault"].global_uint("paused") == 1
    assert env["voi"].global_uint("paused") == 0
    assert "no pauser key is configured" in caplog.text

    Relayer(bridge, services, env["deployer_sk"], pauser_sk=env["pauser_sk"]).run_once()
    assert env["voi"].global_uint("paused") == 1


def test_cleanup_claimed_transfer_returns_mbr_once(env):  # noqa: F811
    nonce = lock(env)
    mint_locked(env, nonce, net_of(300_000))
    assert env["vault"].client.application_box_by_name(
        env["vault"].app_id, b"T" + nonce.to_bytes(8, "big")
    )
    before = env["client"].account_info(env["user_addr"])["amount"]
    idx, sigs = _cleanup_sigs(env, env["vault"], env["algo_gh"], nonce)
    call_app(
        env["client"],
        env["user_sk"],
        env["vault"],
        CLEANUP,
        [nonce, idx, sigs],
        boxes=[b"G", b"T" + nonce.to_bytes(8, "big")],
        accounts=[env["user_addr"]],
    )
    after = env["client"].account_info(env["user_addr"])["amount"]
    # The application call fee is 200_000; cleanup returns the 38_100 transfer-box MBR.
    assert after == before - 200_000 + 38_100
    with pytest.raises(Exception):
        env["vault"].client.application_box_by_name(
            env["vault"].app_id, b"T" + nonce.to_bytes(8, "big")
        )
    expect_fail(
        lambda: call_app(
            env["client"],
            env["user_sk"],
            env["vault"],
            CLEANUP,
            [nonce, idx, sigs],
            boxes=[b"G", b"T" + nonce.to_bytes(8, "big")],
            accounts=[env["user_addr"]],
        ),
        "no claimed transfer",
        "AlgorandUsdcVault",
    )
    _ = TRANSFER_BOX_MBR


def test_refund_fallback_when_sender_opted_out(env):  # noqa: F811
    fallback, fallback_sk = other_user(env)
    nonce = lock(env)
    remaining = asset_balance(env["client"], env["user_addr"], env["usdc"])
    if remaining:
        transfer_asset(env["client"], env["user_sk"], env["deployer_addr"], env["usdc"], remaining)
    close = AssetTransferTxn(
        env["user_addr"],
        env["client"].suggested_params(),
        env["user_addr"],
        0,
        env["usdc"],
        close_assets_to=env["deployer_addr"],
    )
    send(env["client"], close.sign(env["user_sk"]))
    expire(env)
    expect_fail(lambda: _submit_refund(env, nonce), None, "AlgorandUsdcVault")
    # The failed refund rolled back, so the transfer box is still present.
    _submit_refund(env, nonce, refund_to=fallback)
    assert asset_balance(env["client"], fallback, env["usdc"]) >= net_of(300_000)
    _ = fallback_sk


def test_refund_bucket_is_independent_of_mint_outflow(env):  # noqa: F811
    other_addr, other_sk = other_user(env)
    first = lock(env, PER_TX_CAP)
    remaining_refund = PER_TX_CAP - net_of(PER_TX_CAP)
    second = decode_uint64_return(
        lock_usdc(env, gross_for_net(remaining_refund + 1), recipient=other_addr, user_sk=other_sk)
    )
    advance_time([env["client"], env["voi_client"]], env["user_sk"], PAST_DEADLINE)
    freeze_time([env["client"], env["voi_client"]])
    _submit_refund(env, first)
    assert env["vault"].global_uint("refund_epoch_outflow") == net_of(PER_TX_CAP)
    used_mint = env["voi"].global_uint("epoch_outflow")
    minter, minter_sk = other_user(env)
    mint_locked(
        env,
        decode_uint64_return(lock_usdc(env, gross_for_net(1), recipient=minter, user_sk=minter_sk)),
        1,
        recipient=minter,
    )
    assert env["voi"].global_uint("epoch_outflow") >= used_mint
    expect_fail(
        lambda: call_app(
            env["client"],
            env["user_sk"],
            env["vault"],
            REFUND,
            [second, other_addr, *_refund_sigs_for_other(env, second, other_addr)],
            boxes=[b"G", b"T" + second.to_bytes(8, "big"), *wallet_boxes(other_addr)],
            foreign_assets=[env["usdc"]],
            accounts=[other_addr],
        ),
        "epoch rate limit exceeded",
        "AlgorandUsdcVault",
    )
    unfreeze_time([env["client"], env["voi_client"]])


def _refund_sigs_for_other(env, nonce: int, refund_to: str):
    vault = env["vault"]
    box = vault.client.application_box_by_name(vault.app_id, b"T" + nonce.to_bytes(8, "big"))
    import base64

    record = base64.b64decode(box["value"])
    return sign_admin(
        env["guardians"],
        action=MSG_REFUND,
        genesis=env["algo_gh"],
        app_id=vault.app_id,
        extra=refund_extra(nonce=nonce, record=record, refund_to=refund_to),
        guardian_epoch=vault.global_uint("guardian_epoch"),
    )


def test_propose_rotation_rejects_distant_expiry(env):  # noqa: F811
    new = make_guardians(3)
    last = env["client"].status()["last-round"]
    expect_fail(
        lambda: propose_rotation(
            env, env["vault"], env["client"], new, expiry=last + MAX_PROPOSAL_LIFETIME_ROUNDS + 50
        ),
        "rotation expiry too far",
        "AlgorandUsdcVault",
    )
    propose_rotation(env, env["vault"], env["client"], new, expiry=last + 200)
    assert env["vault"].global_uint("pending_ready_round") > 0


def test_guardian_http_auth_rate_limit_and_non_loopback(env, bridge):  # noqa: F811
    guardian = Guardian(bridge, LocalSigner(env["guardians"].keys[0]))
    with pytest.raises(RuntimeError, match="non-loopback"):
        make_server(guardian, "0.0.0.0", 0, token=None)

    server = make_server(guardian, "127.0.0.1", 0, token="secret", rate_limit=2, rate_window=60)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/health"
        with pytest.raises(HTTPError) as denied:
            urlopen(url, timeout=5)
        assert denied.value.code == 401
        req = Request(url, headers={"Authorization": "Bearer secret"})
        assert json.loads(urlopen(req, timeout=5).read())["public_key"]
        with pytest.raises(HTTPError) as limited:
            urlopen(req, timeout=5)
        assert limited.value.code == 429
        assert server.timeout == 10
    finally:
        server.shutdown()
        server.server_close()


def test_http_fetch_caps_guardian_response_size():
    class Huge(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            payload = b"{" + b"a" * (MAX_GUARDIAN_RESPONSE_BYTES + 10)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):  # noqa: A003
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Huge)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        fetch = http_fetch(f"http://127.0.0.1:{server.server_port}", 5)
        with pytest.raises(RuntimeError, match="64 KiB"):
            fetch("health")
    finally:
        server.shutdown()
        server.server_close()


def test_insecure_local_signer_requires_opt_in(monkeypatch):
    monkeypatch.setenv("SEED", "11" * 32)
    monkeypatch.delenv(INSECURE_LOCAL_ENV, raising=False)
    with pytest.raises(RuntimeError, match="insecure-local"):
        load_signer({"type": "insecure-local", "seed_env": "SEED"})
    monkeypatch.setenv(INSECURE_LOCAL_ENV, "1")
    signer = load_signer({"type": "insecure-local", "seed_env": "SEED"})
    assert len(signer.public_key) == 32


def test_relayer_persists_scan_cursor(env, bridge, tmp_path):  # noqa: F811
    monitor = WalletMonitor(tmp_path / "cursor.sqlite")
    nonce = lock(env)
    relayer = Relayer(
        bridge, fetchers(bridge, env["guardians"]), env["deployer_sk"], monitor=monitor
    )
    assert relayer.run_once() == {("vault", nonce): "claimed"}
    assert monitor.relayer_cursor("vault") == nonce
    restarted = Relayer(
        bridge, fetchers(bridge, env["guardians"]), env["deployer_sk"], monitor=monitor
    )
    assert restarted.run_once() == {}
    later = lock(env, gross_for_net(1))
    assert restarted.run_once() == {("vault", later): "claimed"}
    assert monitor.relayer_cursor("vault") == later
