"""Operational-risk tests: custody, issuer freeze, relayer liveness, stuck transfers.

These drive the production guardian, relayer, monitor, and admin code against
the compiled contracts on two real private networks.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from algosdk import mnemonic
from algosdk.constants import ZERO_ADDRESS
from algosdk.transaction import AssetFreezeTxn, AssetTransferTxn

from bridge_lib import admin
from bridge_lib.chain import Bridge, Side
from bridge_lib.guardian import Guardian, Refused, make_server
from bridge_lib.monitor import check
from bridge_lib.relayer import Relayer, http_fetch
from bridge_lib.signers import LocalSigner, Pkcs11Signer
from tests.support import (
    ROOT,
    advance_rounds,
    advance_time,
    asset_balance,
    decode_uint64_return,
    gross_for_net,
    make_guardians,
    net_of,
    send,
    transfer_amount,
    transfer_asset,
)
from tests.test_bridge import (
    PER_TX_CAP,
    THRESHOLD,
    TIMELOCK,
    TRANSFER_TTL,
    burn_bridged,
    env,  # noqa: F401
    expect_fail,
    lock_usdc,
    mint_locked,
    release_burned,
)

AMOUNT = 300_000
NET_AMOUNT = net_of(AMOUNT)
PAST_DEADLINE = TRANSFER_TTL + 1_000


@pytest.fixture
def bridge(env):  # noqa: F811
    return Bridge(
        Side("vault", env["client"], env["vault"].app_id),
        Side("voi", env["voi_client"], env["voi"].app_id),
    )


def fetchers(bridge, guardians):
    """In-process guardians with the same interface as http_fetch."""

    def wrap(guardian):
        def fetch(path):
            parts = path.split("/")
            if parts == ["health"]:
                return guardian.health()
            try:
                return guardian.attest(parts[1], parts[2], int(parts[3]))
            except Refused as exc:
                return {"error": str(exc)}

        return fetch

    return [wrap(Guardian(bridge, LocalSigner(key))) for key in guardians.keys]


def lock(env, amount=AMOUNT):  # noqa: F811
    return decode_uint64_return(lock_usdc(env, amount))


def burn(env, amount=NET_AMOUNT):  # noqa: F811
    return decode_uint64_return(burn_bridged(env, amount))


def expire(env):  # noqa: F811
    advance_time([env["client"], env["voi_client"]], env["user_sk"], PAST_DEADLINE)


def set_frozen(env, target, frozen):  # noqa: F811
    client = env["client"]
    txn = AssetFreezeTxn(env["deployer_addr"], client.suggested_params(), env["usdc"], target, frozen)
    send(client, txn.sign(env["deployer_sk"]))


def sign_all(action, guardians, indices=None):
    keys = guardians.keys if indices is None else [guardians.keys[i] for i in indices]
    return [admin.sign(action, LocalSigner(key)) for key in keys]


def quorum(bridge, guardians, kind, source, nonce):
    """Signatures built without the guardian policy, as a careless quorum would."""
    src, dst = bridge.route(source)
    vault_state, voi_state = bridge.states()
    src_state, dst_state = (vault_state, voi_state) if source == "vault" else (voi_state, vault_state)
    transfer = src.transfer(nonce)
    if kind == "claim":
        digest = bridge.claim_digest(src, dst, dst_state, transfer)
    else:
        digest = bridge.refund_digest(src, src_state, transfer)
    return transfer, src_state, dst_state, digest, guardians.attest_indices(digest, [0, 1])


# --- Unmatched transfers ---------------------------------------------------


def test_unmatched_lock_is_refunded_once_and_cannot_then_be_minted(env, bridge):  # noqa: F811
    before = asset_balance(env["client"], env["user_addr"], env["usdc"])
    nonce = lock(env)
    transfer, src_state, dst_state, _, (idx, sigs) = quorum(bridge, env["guardians"], "refund", "vault", nonce)
    refund = lambda: bridge.submit_refund(env["user_sk"], bridge.vault, src_state, transfer, idx, sigs)  # noqa: E731
    expect_fail(refund, "transfer deadline not passed", "AlgorandUsdcVault")

    claim = quorum(bridge, env["guardians"], "claim", "vault", nonce)
    expire(env)
    # A fully signed mint is dead after the deadline, which is what makes refunds safe.
    expect_fail(
        lambda: bridge.submit_claim(
            env["user_sk"], bridge.vault, bridge.voi, dst_state, transfer, claim[3], *claim[4]
        ),
        "attestation expired",
        "VoiUsdcBridge",
    )
    refund()
    assert asset_balance(env["client"], env["user_addr"], env["usdc"]) == before - (AMOUNT - NET_AMOUNT)
    assert env["vault"].global_uint("total_locked") == 0
    assert env["vault"].global_uint("voi_liquidity_surplus") == AMOUNT - NET_AMOUNT
    expect_fail(refund, "no refundable transfer", "AlgorandUsdcVault")


def test_refund_needs_a_quorum_and_only_pays_the_sender(env, bridge):  # noqa: F811
    nonce = lock(env)
    expire(env)
    transfer, src_state, _, digest, _ = quorum(bridge, env["guardians"], "refund", "vault", nonce)
    one = env["guardians"].attest_indices(digest, [0])
    expect_fail(
        lambda: bridge.submit_refund(env["user_sk"], bridge.vault, src_state, transfer, *one),
        "below threshold",
        "AlgorandUsdcVault",
    )
    assert transfer.sender == env["user_addr"]


def test_burn_that_cannot_be_released_is_refunded(env, bridge):  # noqa: F811
    mint_locked(env, lock(env), NET_AMOUNT)
    set_frozen(env, env["user_addr"], True)  # Circle freezes the recipient.
    nonce = burn(env)
    released = transfer_amount(env["voi"], nonce)
    expect_fail(lambda: release_burned(env, nonce, released), "frozen")
    relayer = Relayer(bridge, fetchers(bridge, env["guardians"]), env["deployer_sk"])
    assert relayer.run_once()[("voi", nonce)].startswith("pending")
    expire(env)
    assert relayer.run_once() == {("voi", nonce): "refunded"}
    # Refund returns the stored net principal; the burn fee stays in the Voi reserve.
    assert asset_balance(env["voi_client"], env["user_addr"], env["bridged"]) == released
    assert env["voi"].global_uint("total_minted") == env["vault"].global_uint("total_locked") == NET_AMOUNT


def test_guardian_refuses_unsafe_signatures(env, bridge):  # noqa: F811
    guardian = Guardian(bridge, LocalSigner(env["guardians"].keys[0]))
    nonce = lock(env)
    with pytest.raises(Refused, match="may still honor"):
        guardian.attest("refund", "vault", nonce)
    with pytest.raises(Refused, match="no open transfer"):
        guardian.attest("claim", "vault", nonce + 1)
    mint_locked(env, nonce, NET_AMOUNT)
    expire(env)
    # The double-spend case: minted on Voi, then a refund requested on Algorand.
    with pytest.raises(Refused, match="already claimed"):
        guardian.attest("refund", "vault", nonce)
    stale = lock(env)
    expire(env)
    with pytest.raises(Refused, match="deadline passed"):
        guardian.attest("claim", "vault", stale)


# --- Relayer liveness and rotation -----------------------------------------


def rotate(env, bridge, side, old, new):  # noqa: F811
    client = side.client
    expiry = client.status()["last-round"] + 200
    build = lambda: admin.build(side, "rotate", keys=new.pubkeys, threshold=THRESHOLD, expiry_round=expiry)  # noqa: E731
    admin.submit(side, build(), sign_all(build(), old, [0, 1]), env["user_sk"])
    accept = admin.build(side, "accept-rotation")
    parts = sign_all(accept, new)
    advance_rounds(client, env["user_sk"], TIMELOCK + 1)
    admin.submit(side, accept, parts, env["user_sk"])


def test_relayer_completes_transfers_across_a_rotation_without_manual_steps(env, bridge):  # noqa: F811
    old, new = env["guardians"], make_guardians(3)
    nonce = lock(env)
    stale = quorum(bridge, old, "claim", "vault", nonce)
    rotate(env, bridge, bridge.voi, old, new)
    transfer, _, dst_state, digest, signatures = stale
    expect_fail(
        lambda: bridge.submit_claim(
            env["user_sk"], bridge.vault, bridge.voi, dst_state, transfer, digest, *signatures
        ),
        "invalid guardian signature",
        "VoiUsdcBridge",
    )

    # Old and new services run side by side; the vault still uses the old set.
    services = fetchers(bridge, old) + fetchers(bridge, new)
    relayer = Relayer(bridge, services, env["deployer_sk"])
    assert relayer.run_once() == {("vault", nonce): "claimed"}
    burned = burn(env)
    assert relayer.run_once() == {("voi", burned): "claimed"}
    assert relayer.run_once() == {}
    dust = lock(env, gross_for_net(1))
    picky = Relayer(bridge, services, env["deployer_sk"], min_amount=2)
    assert picky.run_once() == {("vault", dust): "skipped: below the relayer's minimum"}
    assert relayer.run_once() == {("vault", dust): "claimed"}
    assert Relayer(bridge, services, env["deployer_sk"]).run_once() == {}  # A restart finds nothing.


def test_relayer_over_http_survives_bad_guardians(env, bridge):  # noqa: F811
    nonce = lock(env)
    servers = [
        make_server(Guardian(bridge, LocalSigner(key)), "127.0.0.1", 0)
        for key in [*env["guardians"].keys[:2], *make_guardians(3).keys[:1]]  # Last is an impostor.
    ]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        live = [http_fetch(f"http://127.0.0.1:{s.server_port}", 5) for s in servers]
        dead = http_fetch("http://127.0.0.1:9", 1)
        tampered = lambda path: {**live[0](path), "signature": "00" * 64}  # noqa: E731
        short = Relayer(bridge, [live[0], live[2], dead, tampered], env["deployer_sk"])
        assert "1 of 2 signatures" in short.run_once()[("vault", nonce)]
        assert live[0]("attest/claim/vault/99999999999999999999999")["error"]
        full = Relayer(bridge, [dead, tampered, *live], env["deployer_sk"])
        assert full.run_once() == {("vault", nonce): "claimed"}
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


# --- Issuer freeze and clawback --------------------------------------------


def test_issuer_freeze_pauses_the_vault_and_stops_new_mints(env, bridge):  # noqa: F811
    nonce = lock(env)
    trip = lambda: bridge.vault.call(  # noqa: E731
        env["user_sk"], "pause_if_impaired()void", [], assets=[env["usdc"]], fee=1_000
    )
    expect_fail(trip, "vault not impaired", "AlgorandUsdcVault")

    set_frozen(env, env["vault"].address, True)
    services = fetchers(bridge, env["guardians"])
    with pytest.raises(Refused, match="frozen by the issuer"):
        Guardian(bridge, LocalSigner(env["guardians"].keys[0])).attest("claim", "vault", nonce)
    assert "vault-impaired" in {a.code for a in check(bridge, services)}
    outcome = Relayer(bridge, services, env["deployer_sk"]).run_once()
    assert env["vault"].global_uint("paused") == 1
    assert "paused" in outcome[("vault", nonce)]
    assert env["voi"].global_uint("total_minted") == 0


def test_issuer_clawback_halts_and_recapitalization_restores_service(env, bridge):  # noqa: F811
    client = env["client"]
    mint_locked(env, lock(env), NET_AMOUNT)
    nonce = burn(env, 150_000)
    released = transfer_amount(env["voi"], nonce)
    claw = AssetTransferTxn(
        env["deployer_addr"], client.suggested_params(), env["deployer_addr"], 1,
        env["usdc"], revocation_target=env["vault"].address,
    )
    send(client, claw.sign(env["deployer_sk"]))
    # No first-come-first-served run on what is left.
    expect_fail(lambda: release_burned(env, nonce, released), "vault under-backed", "AlgorandUsdcVault")
    expect_fail(lambda: lock_usdc(env, 200_000), "vault under-backed", "AlgorandUsdcVault")
    transfer_asset(client, env["deployer_sk"], env["vault"].address, env["usdc"], 1)
    release_burned(env, nonce, released)


# --- Guardian custody ------------------------------------------------------


def test_rotation_requires_every_new_key_to_sign(env, bridge):  # noqa: F811
    new = make_guardians(3)
    side = bridge.vault
    expiry = side.client.status()["last-round"] + 200
    action = admin.build(side, "rotate", keys=new.pubkeys, threshold=THRESHOLD, expiry_round=expiry)
    admin.submit(side, action, sign_all(action, env["guardians"], [0, 1]), env["user_sk"])
    advance_rounds(side.client, env["user_sk"], TIMELOCK + 1)
    accept = admin.build(side, "accept-rotation")
    with pytest.raises(RuntimeError, match="2 of 3 required"):
        admin.combine(accept, sign_all(accept, new, [0, 1]))
    good = b"".join(bytes.fromhex(p["signature"]) for p in sign_all(accept, new))
    for bad, reason in ((good[:128], "signature length"), (good[:128] + good[:64], "invalid guardian signature")):
        expect_fail(
            lambda bad=bad: side.call(
                env["user_sk"], accept.method, [bad], payment=0, boxes=accept.boxes
            ),
            reason,
            "AlgorandUsdcVault",
        )
    # The old set still works, and can cancel the unusable rotation.
    cancel = admin.build(side, "cancel-rotation")
    admin.submit(side, cancel, sign_all(cancel, env["guardians"], [1, 2]), env["user_sk"])
    assert side.state()["pending_ready_round"] == 0


def recovery_propose(env, side, new, sk):  # noqa: F811
    return side.call(
        sk, "recovery_propose_rotation(pay,byte[],uint64)void", [new.pubkeys, THRESHOLD],
        payment=2_500 + 400 * 97, boxes=[b"P"],
    )


def test_recovery_replaces_a_lost_quorum_and_frees_stuck_funds(env, bridge):  # noqa: F811
    nonce = lock(env)
    new = make_guardians(3)  # Every original guardian key is gone.
    expect_fail(lambda: recovery_propose(env, bridge.voi, new, env["user_sk"]), "only recovery", "VoiUsdcBridge")
    for side in (bridge.vault, bridge.voi):
        recovery_propose(env, side, new, env["recovery_sk"])
        accept = admin.build(side, "accept-rotation")
        parts = sign_all(accept, new)
        advance_rounds(side.client, env["user_sk"], TIMELOCK + 1)
        contract = "AlgorandUsdcVault" if side.kind == "vault" else "VoiUsdcBridge"
        # The ordinary timelock is not enough for a recovery rotation.
        expect_fail(lambda s=side, a=accept, p=parts: admin.submit(s, a, p, env["user_sk"]), "timelock active", contract)
        advance_rounds(side.client, env["user_sk"], TIMELOCK * 6)
        admin.submit(side, accept, parts, env["user_sk"])
    relayer = Relayer(bridge, fetchers(bridge, new), env["deployer_sk"])
    assert relayer.run_once() == {("vault", nonce): "claimed"}


def test_live_guardians_can_cancel_and_disable_recovery(env, bridge):  # noqa: F811
    side = bridge.vault
    recovery_propose(env, side, make_guardians(3), env["recovery_sk"])
    cancel = admin.build(side, "cancel-rotation")
    admin.submit(side, cancel, sign_all(cancel, env["guardians"], [0, 1]), env["user_sk"])
    disable = admin.build(side, "set-recovery", address=ZERO_ADDRESS)
    admin.submit(side, disable, sign_all(disable, env["guardians"], [0, 1]), env["user_sk"])
    expect_fail(
        lambda: recovery_propose(env, side, make_guardians(3), env["recovery_sk"]),
        "recovery disabled",
        "AlgorandUsdcVault",
    )


def test_old_pauser_approval_cannot_be_replayed(env, bridge):  # noqa: F811
    side = bridge.vault
    first = admin.build(side, "set-pauser", address=env["user_addr"])
    parts = sign_all(first, env["guardians"], [0, 1])
    admin.submit(side, first, parts, env["user_sk"])
    second = admin.build(side, "set-pauser", address=env["pauser_addr"])
    admin.submit(side, second, sign_all(second, env["guardians"], [0, 1]), env["user_sk"])
    expect_fail(
        lambda: admin.submit(side, first, parts, env["user_sk"]), "invalid guardian signature", "AlgorandUsdcVault"
    )


@pytest.mark.parametrize("kind", ["vault", "voi"])
def test_old_unpause_proposal_cannot_be_replayed_after_a_later_pause(env, bridge, kind):  # noqa: F811
    side = getattr(bridge, kind)
    contract = "AlgorandUsdcVault" if kind == "vault" else "VoiUsdcBridge"
    pause = lambda: side.call(env["pauser_sk"], "pause()void", [], fee=1_000)  # noqa: E731
    pause()
    proposal = admin.build(side, "propose-unpause")
    parts = sign_all(proposal, env["guardians"])
    admin.submit(side, proposal, parts, env["user_sk"])
    pause()  # Pausing again clears the proposal.
    assert side.state()["unpause_ready_round"] == 0
    expect_fail(
        lambda: admin.submit(side, proposal, parts, env["user_sk"]), "invalid guardian signature", contract
    )
    fresh = admin.build(side, "propose-unpause")
    admin.submit(side, fresh, sign_all(fresh, env["guardians"]), env["user_sk"])
    advance_rounds(side.client, env["user_sk"], TIMELOCK + 1)
    unpause = admin.build(side, "unpause")
    admin.submit(side, unpause, sign_all(unpause, env["guardians"]), env["user_sk"])
    assert side.state()["paused"] == 0


@pytest.mark.parametrize("kind", ["vault", "voi"])
def test_no_guardian_approval_works_twice(env, bridge, kind):  # noqa: F811
    """Use each approval, restore the state it needs, then submit it again."""
    side = getattr(bridge, kind)
    other = bridge.voi if kind == "vault" else bridge.vault
    contract = "AlgorandUsdcVault" if kind == "vault" else "VoiUsdcBridge"
    guardians, sk = env["guardians"], env["user_sk"]
    used = {}

    def use(name, **kwargs):
        action = admin.build(side, name, **kwargs)
        parts = sign_all(action, guardians)
        admin.submit(side, action, parts, sk)
        used[name] = (action, parts)

    def replay(name, on=side, label=contract):
        action, parts = used[name]
        expect_fail(lambda: admin.submit(on, action, parts, sk), "invalid guardian signature", label)

    use("set-pauser", address=env["user_addr"])
    # The other contract has the same guardians and nonce, but a different app and chain.
    replay("set-pauser", other, "VoiUsdcBridge" if kind == "vault" else "AlgorandUsdcVault")
    use("set-recovery", address=ZERO_ADDRESS)
    replay("set-pauser")
    replay("set-recovery")
    admin_action = admin.build(side, "set-pauser", address=env["pauser_addr"])
    admin.submit(side, admin_action, sign_all(admin_action, guardians), sk)

    pause = lambda: side.call(env["pauser_sk"], "pause()void", [], fee=1_000)  # noqa: E731
    pause()
    use("propose-unpause")
    advance_rounds(side.client, sk, TIMELOCK + 1)
    use("unpause")
    pause()
    replay("propose-unpause")
    side.call(env["pauser_sk"], "propose_unpause()void", [], fee=1_000)
    advance_rounds(side.client, sk, TIMELOCK + 1)
    replay("unpause")

    new = make_guardians(3)
    expiry = side.client.status()["last-round"] + 500
    use("rotate", keys=new.pubkeys, threshold=THRESHOLD, expiry_round=expiry)
    use("cancel-rotation")
    replay("rotate")
    fresh = admin.build(side, "rotate", keys=new.pubkeys, threshold=THRESHOLD, expiry_round=expiry)
    admin.submit(side, fresh, sign_all(fresh, guardians), sk)
    replay("cancel-rotation")


def _softhsm_module() -> str | None:
    candidates = [os.environ.get("SOFTHSM2_MODULE", ""), "/usr/lib/softhsm/libsofthsm2.so",
                  "/usr/lib64/pkcs11/libsofthsm2.so", "/opt/homebrew/lib/softhsm/libsofthsm2.so"]
    return next((path for path in candidates if path and Path(path).exists()), None)


@pytest.mark.skipif(_softhsm_module() is None, reason="SoftHSM is not installed")
def test_hsm_guardian_signature_is_accepted_on_chain(env, bridge, tmp_path, monkeypatch):  # noqa: F811
    module = _softhsm_module()
    (tmp_path / "tokens").mkdir()
    (tmp_path / "conf").write_text(f"directories.tokendir = {tmp_path / 'tokens'}\nlog.level = ERROR\n")
    monkeypatch.setenv("SOFTHSM2_CONF", str(tmp_path / "conf"))
    pkcs11 = pytest.importorskip("pkcs11")
    from pkcs11 import Attribute, KeyType
    from pkcs11.util.ec import encode_named_curve_parameters

    # One token per guardian, as in production.
    names = ("g0", "g1", "g2", "leaky")
    for name in names:
        subprocess.run(
            ["softhsm2-util", "--init-token", "--free", "--label", name, "--so-pin", "1234", "--pin", "1234"],
            check=True, capture_output=True,
        )
    for name in names:
        with pkcs11.lib(module).get_token(token_label=name).open(user_pin="1234", rw=True) as session:
            params = session.create_domain_parameters(
                KeyType.EC_EDWARDS, {Attribute.EC_PARAMS: encode_named_curve_parameters("1.3.101.112")}, local=True
            )
            params.generate_keypair(
                mechanism=pkcs11.Mechanism.EC_EDWARDS_KEY_PAIR_GEN, store=True, label="guardian",
                private_template={Attribute.EXTRACTABLE: name == "leaky", Attribute.SENSITIVE: True},
            )
    with pytest.raises(RuntimeError, match="non-extractable"):
        Pkcs11Signer(module, "leaky", "guardian", "1234")
    signers = [Pkcs11Signer(module, f"g{i}", "guardian", "1234") for i in range(3)]

    side = bridge.vault
    keys = b"".join(s.public_key for s in signers)
    expiry = side.client.status()["last-round"] + 200
    action = admin.build(side, "rotate", keys=keys, threshold=THRESHOLD, expiry_round=expiry)
    admin.submit(side, action, sign_all(action, env["guardians"], [0, 1]), env["user_sk"])
    accept = admin.build(side, "accept-rotation")
    parts = [admin.sign(accept, signer) for signer in signers]
    advance_rounds(side.client, env["user_sk"], TIMELOCK + 1)
    admin.submit(side, accept, parts, env["user_sk"])
    assert side.guardian_keys() == [s.public_key for s in signers]


# --- Monitoring and the command line ---------------------------------------


def test_monitor_reports_quorum_rotation_and_stuck_transfers(env, bridge):  # noqa: F811
    services = fetchers(bridge, env["guardians"])
    assert check(bridge, services) == []
    codes = lambda s=services: {(a.severity, a.code) for a in check(bridge, s)}  # noqa: E731
    assert codes(services[:2]) == {("warning", "guardian-down")}
    assert codes(services[:1]) == {("critical", "no-quorum")}
    lock(env)
    recovery_propose(env, bridge.voi, make_guardians(3), env["recovery_sk"])
    expire(env)
    assert codes() == {("critical", "rotation-pending"), ("warning", "refund-due")}


def test_command_line_ceremony_relay_and_monitor(env, bridge, tmp_path):  # noqa: F811
    from tests.support import ALGOD_DIR, VOI_ALGOD_DIR

    guardians = env["guardians"]
    servers = [make_server(Guardian(bridge, LocalSigner(k)), "127.0.0.1", 0) for k in guardians.keys]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    config = {
        "vault": {"algod_url": env["client"].algod_address, "algod_token_env": "T1", "app_id": env["vault"].app_id},
        "voi": {"algod_url": env["voi_client"].algod_address, "algod_token_env": "T2", "app_id": env["voi"].app_id},
        "guardians": [f"http://127.0.0.1:{s.server_port}" for s in servers],
        "submitter_mnemonic_env": "SUBMITTER",
        "wallet_monitor_path": str(tmp_path / "wallet_monitor.sqlite"),
        "signer": {"type": "insecure-local", "seed_env": "SEED"},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))

    def run(*args, seed=b"", code=0):
        environ = {
            **os.environ, "SEED": seed.hex(), "SUBMITTER": mnemonic.from_private_key(env["deployer_sk"]),
            "T1": (ALGOD_DIR / "algod.token").read_text().strip(),
            "T2": (VOI_ALGOD_DIR / "algod.token").read_text().strip(),
        }
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts/bridgectl.py"), "--config", str(path), *args],
            env=environ, capture_output=True, text=True,
        )
        assert done.returncode == code, done.stderr
        return done

    try:
        lock(env, PER_TX_CAP)
        run("relay", "--once")
        assert env["voi"].global_uint("total_minted") == net_of(PER_TX_CAP)
        assert json.loads(run("monitor").stdout) == []
        what = ["set-recovery", "--side", "voi", "--address", ZERO_ADDRESS]
        files = []
        for i in (0, 2):
            signed = run("admin", "sign", *what, seed=bytes(guardians.keys[i]))
            assert ZERO_ADDRESS in signed.stderr  # The signer sees what it means.
            files.append(tmp_path / f"{i}.json")
            files[-1].write_text(signed.stdout)
        run("admin", "submit", *what, "--signatures", *map(str, files))
        assert env["voi"].global_bytes("recovery") == bytes(32)
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
    # A monitor that cannot reach the bridge reports critical, not healthy.
    config["vault"]["algod_url"] = "http://127.0.0.1:9"
    path.write_text(json.dumps(config))
    run("monitor", code=2)
