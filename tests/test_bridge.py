from __future__ import annotations

import pytest
from algosdk.transaction import OnComplete
from algosdk.error import AlgodHTTPError

from bridge_lib.attestation import MSG_CANCEL_ROTATE, MSG_ROTATE, MSG_UNPAUSE
from tests.support import (
    BridgeApp,
    advance_rounds,
    asset_balance,
    axfer,
    call_app,
    claim_boxes,
    create_usdc,
    decode_uint64_return,
    deploy_app,
    fund,
    genesis_hash,
    make_guardians,
    new_account,
    opt_in,
    payment,
    sign_admin,
    sign_transfer,
    transfer_asset,
)

VAULT_CREATE = "create(uint64,byte[],byte[],address,uint64,uint64,uint64,uint64)void"
VAULT_BOOTSTRAP = "bootstrap(pay,uint64,byte[],uint64)void"
VOI_CREATE = "create(uint64,byte[],byte[],address,uint64,uint64,uint64,uint64)void"
VOI_BOOTSTRAP = "bootstrap(pay,byte[],uint64)uint64"
LOCK = "lock(axfer,address)uint64"
RELEASE = "release(pay,uint64,uint64,address,uint64,uint64,byte[],byte[])void"
MINT = "mint(pay,uint64,uint64,address,uint64,uint64,byte[],byte[])void"
BURN = "burn(axfer,address)uint64"

PER_TX_CAP = 1_000_000
EPOCH_CAP = 2_000_000
EPOCH_LENGTH = 40
TIMELOCK = 4
THRESHOLD = 2


def _pc_error_messages(pc: int, contract: str | None = None) -> list[str]:
    import json
    from tests.support import ARTIFACTS

    names = (contract,) if contract else ("AlgorandUsdcVault", "VoiUsdcBridge")
    found: list[str] = []
    for name in names:
        spec = json.loads((ARTIFACTS / f"{name}.arc56.json").read_text())
        for entry in spec["sourceInfo"]["approval"]["sourceInfo"]:
            if pc in entry.get("pc", []) and entry.get("errorMessage"):
                found.append(entry["errorMessage"])
    return found


def expect_fail(fn, needle: str | None = None, contract: str | None = None) -> None:
    with pytest.raises((AlgodHTTPError, RuntimeError, Exception)) as exc:
        fn()
    message = str(exc.value)
    if needle is None:
        return
    if needle in message:
        return
    pc = None
    if "pc=" in message:
        pc = int(message.split("pc=")[1].split(".")[0].split()[0])
    mapped = _pc_error_messages(pc, contract) if pc is not None else []
    assert any(needle in item for item in mapped), f"{message} mapped={mapped}"


@pytest.fixture
def env(client, dispenser):
    gh = genesis_hash(client)
    guardians = make_guardians(3)
    deployer_addr, deployer_sk = new_account(client, dispenser["sk"], 50_000_000)
    user_addr, user_sk = new_account(client, dispenser["sk"], 30_000_000)
    pauser_addr, pauser_sk = new_account(client, dispenser["sk"], 10_000_000)
    usdc = create_usdc(client, deployer_sk)
    opt_in(client, user_sk, usdc)
    transfer_asset(client, deployer_sk, user_addr, usdc, 10_000_000)

    vault = deploy_app(
        client,
        deployer_sk,
        "AlgorandUsdcVault",
        19,
        4,
        _create_args(VAULT_CREATE, usdc, gh, pauser_addr),
    )
    voi = deploy_app(
        client,
        deployer_sk,
        "VoiUsdcBridge",
        20,
        4,
        _create_args(VOI_CREATE, usdc, gh, pauser_addr),
    )
    fund(client, dispenser["sk"], vault.address, 5_000_000)
    fund(client, dispenser["sk"], voi.address, 5_000_000)

    call_app(
        client,
        deployer_sk,
        vault,
        VAULT_BOOTSTRAP,
        [0, usdc, guardians.pubkeys, THRESHOLD],
        boxes=[b"G"],
        foreign_assets=[usdc],
        extra_txns=[payment(client, deployer_sk, vault.address, 400_000)],
        fee=50_000,
    )
    boot = call_app(
        client,
        deployer_sk,
        voi,
        VOI_BOOTSTRAP,
        [0, guardians.pubkeys, THRESHOLD],
        boxes=[b"G"],
        fee=50_000,
        extra_txns=[payment(client, deployer_sk, voi.address, 500_000)],
    )
    bridged = decode_uint64_return(boot)
    opt_in(client, user_sk, bridged)
    call_app(client, deployer_sk, vault, "set_peer_app(uint64)void", [voi.app_id])
    call_app(client, deployer_sk, voi, "set_peer_app(uint64)void", [vault.app_id])
    return {
        "client": client,
        "gh": gh,
        "guardians": guardians,
        "deployer_sk": deployer_sk,
        "user_addr": user_addr,
        "user_sk": user_sk,
        "pauser_addr": pauser_addr,
        "pauser_sk": pauser_sk,
        "usdc": usdc,
        "bridged": bridged,
        "vault": vault,
        "voi": voi,
        "dispenser_sk": dispenser["sk"],
    }


def _create_args(sig: str, usdc: int, gh: bytes, pauser: str) -> list[bytes]:
    from tests.support import abi_args

    return abi_args(
        sig,
        [usdc, gh, gh, pauser, PER_TX_CAP, EPOCH_CAP, EPOCH_LENGTH, TIMELOCK],
    )


def lock_usdc(env, amount: int, recipient: str | None = None, **axfer_kwargs):
    client = env["client"]
    user_sk = env["user_sk"]
    vault: BridgeApp = env["vault"]
    deposit = axfer(
        client,
        user_sk,
        vault.address,
        amount,
        env["usdc"],
        **axfer_kwargs,
    )
    return call_app(
        client,
        user_sk,
        vault,
        LOCK,
        [0, recipient or env["user_addr"]],
        foreign_assets=[env["usdc"]],
        extra_txns=[deposit],
        accounts=[recipient or env["user_addr"]],
    )


def mint_locked(env, nonce: int, amount: int, recipient: str | None = None, **overrides):
    client = env["client"]
    recipient = recipient or env["user_addr"]
    expiry = overrides.pop("expiry_round", client.status()["last-round"] + 200)
    src_chain = overrides.pop("src_chain", env["gh"])
    dst_chain = overrides.pop("dst_chain", env["gh"])
    src_app = overrides.pop("src_app", env["vault"].app_id)
    dst_app = overrides.pop("dst_app", env["voi"].app_id)
    asset_id = overrides.pop("asset_id", env["usdc"])
    signed_recipient = overrides.pop("signed_recipient", recipient)
    signed_amount = overrides.pop("signed_amount", amount)
    indices = overrides.pop("indices", [0, 1])
    digest, idx, sigs = sign_transfer(
        env["guardians"],
        src_chain=src_chain,
        dst_chain=dst_chain,
        src_app=src_app,
        dst_app=dst_app,
        nonce=nonce,
        asset_id=asset_id,
        recipient=signed_recipient,
        amount=signed_amount,
        expiry_round=expiry,
        indices=indices,
    )
    if "indices_override" in overrides:
        idx = overrides.pop("indices_override")
    if "sigs_override" in overrides:
        sigs = overrides.pop("sigs_override")
    pay = overrides.pop("pay", payment(client, env["user_sk"], env["voi"].address, 40_000))
    return call_app(
        client,
        env["user_sk"],
        env["voi"],
        MINT,
        [0, src_app, nonce, recipient, amount, expiry, idx, sigs],
        boxes=claim_boxes(digest, src_app, nonce),
        foreign_assets=[env["bridged"]],
        accounts=[recipient],
        extra_txns=[pay],
        **overrides,
    )


def burn_bridged(env, amount: int, recipient: str | None = None):
    client = env["client"]
    deposit = axfer(client, env["user_sk"], env["voi"].address, amount, env["bridged"])
    return call_app(
        client,
        env["user_sk"],
        env["voi"],
        BURN,
        [0, recipient or env["user_addr"]],
        foreign_assets=[env["bridged"]],
        extra_txns=[deposit],
        accounts=[recipient or env["user_addr"]],
    )


def release_burned(env, nonce: int, amount: int, recipient: str | None = None, **overrides):
    client = env["client"]
    recipient = recipient or env["user_addr"]
    expiry = overrides.pop("expiry_round", client.status()["last-round"] + 200)
    src_app = overrides.pop("src_app", env["voi"].app_id)
    digest, idx, sigs = sign_transfer(
        env["guardians"],
        src_chain=overrides.pop("src_chain", env["gh"]),
        dst_chain=overrides.pop("dst_chain", env["gh"]),
        src_app=src_app,
        dst_app=overrides.pop("dst_app", env["vault"].app_id),
        nonce=nonce,
        asset_id=overrides.pop("asset_id", env["usdc"]),
        recipient=overrides.pop("signed_recipient", recipient),
        amount=overrides.pop("signed_amount", amount),
        expiry_round=expiry,
        indices=overrides.pop("indices", [0, 1]),
    )
    pay = overrides.pop("pay", payment(client, env["user_sk"], env["vault"].address, 40_000))
    return call_app(
        client,
        env["user_sk"],
        env["vault"],
        RELEASE,
        [0, src_app, nonce, recipient, amount, expiry, idx, sigs],
        boxes=claim_boxes(digest, src_app, nonce),
        foreign_assets=[env["usdc"]],
        accounts=[recipient],
        extra_txns=[pay],
        **overrides,
    )


def test_end_to_end_onramp_and_offramp(env):
    client = env["client"]
    amount = 500_000
    before_user = asset_balance(client, env["user_addr"], env["usdc"])
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    assert env["vault"].global_uint("total_locked") == amount
    mint_locked(env, nonce, amount)
    assert env["voi"].global_uint("total_minted") == amount
    assert asset_balance(client, env["user_addr"], env["bridged"]) == amount
    assert asset_balance(client, env["vault"].address, env["usdc"]) >= amount

    burn = burn_bridged(env, amount)
    burn_nonce = decode_uint64_return(burn)
    assert env["voi"].global_uint("total_minted") == 0
    release_burned(env, burn_nonce, amount)
    assert env["vault"].global_uint("total_locked") == 0
    assert asset_balance(client, env["user_addr"], env["usdc"]) == before_user
    assert asset_balance(client, env["user_addr"], env["bridged"]) == 0


def test_replay_of_claimed_mint_and_release_fails(env):
    amount = 250_000
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    mint_locked(env, nonce, amount)
    expect_fail(lambda: mint_locked(env, nonce, amount), "already consumed")

    burn = burn_bridged(env, amount)
    burn_nonce = decode_uint64_return(burn)
    release_burned(env, burn_nonce, amount)
    expect_fail(lambda: release_burned(env, burn_nonce, amount), "already consumed")


def test_replay_with_different_note_still_fails(env):
    amount = 200_000
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    mint_locked(env, nonce, amount)
    expect_fail(lambda: mint_locked(env, nonce, amount, note=b"reencoded-proof"), "already consumed")


def test_duplicate_guardian_index_rejected(env):
    amount = 150_000
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    digest, idx, sigs = sign_transfer(
        env["guardians"],
        src_chain=env["gh"],
        dst_chain=env["gh"],
        src_app=env["vault"].app_id,
        dst_app=env["voi"].app_id,
        nonce=nonce,
        asset_id=env["usdc"],
        recipient=env["user_addr"],
        amount=amount,
        expiry_round=env["client"].status()["last-round"] + 200,
        indices=[0],
    )
    dup_idx = bytes([0, 0])
    dup_sigs = sigs + sigs
    expect_fail(
        lambda: mint_locked(
            env,
            nonce,
            amount,
            indices_override=dup_idx,
            sigs_override=dup_sigs,
        ),
        "strictly ascending",
    )


def test_wrong_genesis_app_expiry_recipient_amount_and_threshold_fail(env):
    amount = 180_000
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    expect_fail(lambda: mint_locked(env, nonce, amount, src_chain=b"\x99" * 32), "invalid guardian signature", "VoiUsdcBridge")
    expect_fail(lambda: mint_locked(env, nonce, amount, dst_app=env["voi"].app_id + 99), "invalid guardian signature", "VoiUsdcBridge")
    expect_fail(lambda: mint_locked(env, nonce, amount, src_app=env["vault"].app_id + 7), "wrong source app id", "VoiUsdcBridge")
    past = env["client"].status()["last-round"]
    advance_rounds(env["client"], env["user_sk"], 1)
    expect_fail(lambda: mint_locked(env, nonce, amount, expiry_round=past), "attestation expired")
    other, _sk = new_account(env["client"], env["dispenser_sk"])
    expect_fail(
        lambda: mint_locked(env, nonce, amount, recipient=other, signed_recipient=env["user_addr"]),
        "invalid guardian signature",
    )
    expect_fail(
        lambda: mint_locked(env, nonce, amount, signed_amount=amount + 1),
        "invalid guardian signature",
    )
    expect_fail(lambda: mint_locked(env, nonce, amount, indices=[0]), "below threshold")
    mint_locked(env, nonce, amount)


def test_avm_safety_rekey_close_group_and_zero_amount(env):
    client = env["client"]
    amount = 120_000
    expect_fail(
        lambda: lock_usdc(env, 0),
        "zero amount",
    )
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            env["vault"],
            LOCK,
            [0, env["user_addr"]],
            foreign_assets=[env["usdc"]],
        )
    )
    closer, closer_sk = new_account(env["client"], env["dispenser_sk"])
    opt_in(env["client"], closer_sk, env["usdc"])
    transfer_asset(env["client"], env["user_sk"], closer, env["usdc"], amount)

    def close_lock():
        deposit = axfer(
            env["client"],
            closer_sk,
            env["vault"].address,
            amount,
            env["usdc"],
            close_assets_to=closer,
        )
        return call_app(
            env["client"],
            closer_sk,
            env["vault"],
            LOCK,
            [0, closer],
            foreign_assets=[env["usdc"]],
            extra_txns=[deposit],
            accounts=[closer],
        )

    expect_fail(close_lock, "asset_close_to", "AlgorandUsdcVault")
    expect_fail(lambda: lock_usdc(env, amount, rekey_to=env["pauser_addr"]))
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            env["vault"],
            LOCK,
            [0, env["user_addr"]],
            foreign_assets=[env["usdc"]],
            extra_txns=[axfer(client, env["user_sk"], env["vault"].address, amount, env["usdc"])],
            accounts=[env["user_addr"]],
            rekey_to=env["pauser_addr"],
        ),
        "rekey",
        "AlgorandUsdcVault",
    )
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    closer_algo, closer_algo_sk = new_account(client, env["dispenser_sk"], 2_000_000)
    bad_pay = payment(
        client,
        closer_algo_sk,
        env["voi"].address,
        40_000,
        fee=400_000,
        close_remainder_to=env["pauser_addr"],
    )

    def close_mint():
        expiry = client.status()["last-round"] + 200
        digest, idx, sigs = sign_transfer(
            env["guardians"],
            src_chain=env["gh"],
            dst_chain=env["gh"],
            src_app=env["vault"].app_id,
            dst_app=env["voi"].app_id,
            nonce=nonce,
            asset_id=env["usdc"],
            recipient=env["user_addr"],
            amount=amount,
            expiry_round=expiry,
        )
        return call_app(
            client,
            closer_algo_sk,
            env["voi"],
            MINT,
            [0, env["vault"].app_id, nonce, env["user_addr"], amount, expiry, idx, sigs],
            boxes=claim_boxes(digest, env["vault"].app_id, nonce),
            foreign_assets=[env["bridged"]],
            accounts=[env["user_addr"]],
            extra_txns=[bad_pay],
            fee=0,
        )

    expect_fail(close_mint, "close_remainder_to", "VoiUsdcBridge")
    _ = closer_algo
    expect_fail(
        lambda: mint_locked(
            env,
            nonce,
            amount,
            pay=payment(
                client,
                env["user_sk"],
                env["voi"].address,
                40_000,
                rekey_to=env["pauser_addr"],
            ),
        )
    )
    expect_fail(
        lambda: mint_locked(env, nonce, amount, rekey_to=env["pauser_addr"]),
        "rekey",
        "VoiUsdcBridge",
    )
    mint_locked(env, nonce, amount)


def test_rate_limit_pause_unpause_rotation_and_supply(env):
    client = env["client"]
    # Per-tx cap
    lock = lock_usdc(env, PER_TX_CAP + 1)
    nonce = decode_uint64_return(lock)
    expect_fail(lambda: mint_locked(env, nonce, PER_TX_CAP + 1), "per-transaction cap")
    mint_locked_ok = lock_usdc(env, PER_TX_CAP)
    nonce_ok = decode_uint64_return(mint_locked_ok)
    mint_locked(env, nonce_ok, PER_TX_CAP)
    assert env["voi"].global_uint("total_minted") == PER_TX_CAP
    assert env["vault"].global_uint("total_locked") == PER_TX_CAP + 1 + PER_TX_CAP

    # Epoch cap: second mint of PER_TX_CAP fits, third exceeds EPOCH_CAP.
    lock2 = lock_usdc(env, PER_TX_CAP)
    nonce2 = decode_uint64_return(lock2)
    mint_locked(env, nonce2, PER_TX_CAP)
    lock3 = lock_usdc(env, 1)
    nonce3 = decode_uint64_return(lock3)
    expect_fail(lambda: mint_locked(env, nonce3, 1), "epoch rate limit")

    # Pause blocks mint/lock; unpause needs timelock + supermajority.
    call_app(client, env["pauser_sk"], env["vault"], "pause()void", [])
    call_app(client, env["pauser_sk"], env["voi"], "pause()void", [])
    expect_fail(lambda: lock_usdc(env, 10), "paused")
    expect_fail(lambda: mint_locked(env, nonce3, 1), "paused")
    call_app(client, env["pauser_sk"], env["vault"], "propose_unpause()void", [])
    ready = env["vault"].global_uint("unpause_ready_round")
    idx, sigs = sign_admin(
        env["guardians"],
        action=MSG_UNPAUSE,
        genesis=env["gh"],
        app_id=env["vault"].app_id,
        extra=ready.to_bytes(8, "big"),
        indices=[0, 1],
    )
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            env["vault"],
            "execute_unpause(byte[],byte[])void",
            [idx, sigs],
            boxes=[b"G"],
        ),
        "timelock",
    )
    advance_rounds(client, env["user_sk"], TIMELOCK + 1)
    call_app(
        client,
        env["user_sk"],
        env["vault"],
        "execute_unpause(byte[],byte[])void",
        [idx, sigs],
        boxes=[b"G"],
    )
    # Unpause Voi as well so later burns work.
    call_app(client, env["pauser_sk"], env["voi"], "propose_unpause()void", [])
    voi_ready = env["voi"].global_uint("unpause_ready_round")
    vidx, vsigs = sign_admin(
        env["guardians"],
        action=MSG_UNPAUSE,
        genesis=env["gh"],
        app_id=env["voi"].app_id,
        extra=voi_ready.to_bytes(8, "big"),
        indices=[0, 1, 2],
    )
    advance_rounds(client, env["user_sk"], TIMELOCK + 1)
    call_app(
        client,
        env["user_sk"],
        env["voi"],
        "execute_unpause(byte[],byte[])void",
        [vidx, vsigs],
        boxes=[b"G"],
    )
    assert env["vault"].global_uint("paused") == 0
    assert env["voi"].global_uint("paused") == 0

    # After epoch rolls, leftover nonce3 can mint.
    advance_rounds(client, env["user_sk"], EPOCH_LENGTH + 1)
    mint_locked(env, nonce3, 1)
    unmatched = PER_TX_CAP + 1
    assert env["vault"].global_uint("total_locked") == env["voi"].global_uint("total_minted") + unmatched

    # Timelocked guardian rotation with cancel path, then execute.
    new_guardians = make_guardians(3)
    extra = new_guardians.pubkeys + THRESHOLD.to_bytes(8, "big")
    ridx, rsigs = sign_admin(
        env["guardians"],
        action=MSG_ROTATE,
        genesis=env["gh"],
        app_id=env["vault"].app_id,
        extra=extra,
    )
    call_app(
        client,
        env["user_sk"],
        env["vault"],
        "propose_rotation(byte[],uint64,byte[],byte[])void",
        [new_guardians.pubkeys, THRESHOLD, ridx, rsigs],
        boxes=[b"G", b"P"],
    )
    pending_ready = env["vault"].global_uint("pending_ready_round")
    cidx, csigs = sign_admin(
        env["guardians"],
        action=MSG_CANCEL_ROTATE,
        genesis=env["gh"],
        app_id=env["vault"].app_id,
        extra=pending_ready.to_bytes(8, "big"),
    )
    call_app(
        client,
        env["user_sk"],
        env["vault"],
        "cancel_rotation(byte[],byte[])void",
        [cidx, csigs],
        boxes=[b"G", b"P"],
    )
    call_app(
        client,
        env["user_sk"],
        env["vault"],
        "propose_rotation(byte[],uint64,byte[],byte[])void",
        [new_guardians.pubkeys, THRESHOLD, ridx, rsigs],
        boxes=[b"G", b"P"],
    )
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            env["vault"],
            "execute_rotation(pay)void",
            [0],
            extra_txns=[payment(client, env["user_sk"], env["vault"].address, 200_000)],
            boxes=[b"G", b"P"],
        ),
        "timelock",
    )
    advance_rounds(client, env["user_sk"], TIMELOCK + 1)
    call_app(
        client,
        env["user_sk"],
        env["vault"],
        "execute_rotation(pay)void",
        [0],
        extra_txns=[payment(client, env["user_sk"], env["vault"].address, 200_000)],
        boxes=[b"G", b"P"],
    )

    # 1:1 invariant: every minted unit is backed, and the only unmatched lock is the
    # oversized deposit that the per-transaction cap refused to mint.
    unmatched = PER_TX_CAP + 1
    assert env["vault"].global_uint("total_locked") == env["voi"].global_uint("total_minted") + unmatched
    vault_usdc = asset_balance(client, env["vault"].address, env["usdc"])
    assert vault_usdc >= env["vault"].global_uint("total_locked")
    circulating = asset_balance(client, env["user_addr"], env["bridged"])
    assert circulating == env["voi"].global_uint("total_minted")


def test_update_and_delete_are_rejected(env):
    from algosdk.transaction import ApplicationCallTxn
    from tests.support import send

    client = env["client"]
    sp = client.suggested_params()
    approval = (env["vault"].app_id,)
    for on_complete in (OnComplete.UpdateApplicationOC, OnComplete.DeleteApplicationOC):
        txn = ApplicationCallTxn(
            sender=env["user_addr"],
            sp=sp,
            index=env["vault"].app_id,
            on_complete=on_complete,
            approval_program=b"\x06\x81\x01" if on_complete == OnComplete.UpdateApplicationOC else None,
            clear_program=b"\x06\x81\x01" if on_complete == OnComplete.UpdateApplicationOC else None,
        )
        expect_fail(lambda txn=txn: send(client, txn.sign(env["user_sk"])))
    _ = approval
