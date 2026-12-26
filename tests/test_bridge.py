from __future__ import annotations

import pytest
from algosdk import account
from algosdk.constants import ZERO_ADDRESS
from algosdk.transaction import AssetTransferTxn, OnComplete
from algosdk.error import AlgodHTTPError

from bridge_lib.attestation import (
    MSG_CANCEL_ROTATE,
    MSG_GUARDIAN_PROPOSE_UNPAUSE,
    MSG_ROTATE,
    MSG_FLAG_WALLET,
    MSG_SET_PAUSER,
    MSG_UNFLAG_WALLET,
    MSG_UNPAUSE,
    flag_wallet_extra,
    unflag_wallet_extra,
    cancel_rotate_extra,
    rotate_extra,
    set_account_extra,
)
from tests.support import (
    BridgeApp,
    accept_pending,
    sign_acceptances,
    next_transfer_box,
    transfer_deadline,
    advance_rounds,
    advance_time,
    freeze_time,
    unfreeze_time,
    asset_balance,
    axfer,
    call_app,
    claim_boxes,
    create_usdc,
    decode_bool_return,
    decode_uint64_return,
    deploy_app,
    flag_box,
    fund,
    genesis_hash,
    latest_timestamp,
    lock_boxes,
    make_guardians,
    new_account,
    opt_in,
    payment,
    sign_admin,
    sign_transfer,
    transfer_asset,
    transfer_amount,
    wallet_boxes,
    gross_for_net,
    net_of,
)

VAULT_CREATE = "create(uint64,byte[],byte[],address,uint64,uint64,uint64,uint64,uint64,address)void"
VAULT_BOOTSTRAP = "bootstrap(pay,uint64,byte[],uint64,byte[])void"
VOI_CREATE = "create(uint64,byte[],byte[],address,uint64,uint64,uint64,uint64,uint64,address)void"
VOI_BOOTSTRAP = "bootstrap(pay,byte[],uint64,byte[])uint64"
LOCK = "lock(pay,axfer,address)uint64"
RELEASE = "release(pay,uint64,uint64,address,uint64,uint64,byte[],byte[])void"
MINT = "mint(pay,uint64,uint64,address,uint64,uint64,byte[],byte[])void"
BURN = "burn(pay,axfer,address)uint64"
PROPOSE_ROTATION = "propose_rotation(pay,byte[],uint64,uint64,byte[],byte[])void"
EXECUTE_ROTATION = "execute_rotation(pay,byte[])void"
CANCEL_ROTATION = "cancel_rotation(byte[],byte[])void"
GUARDIAN_PROPOSE_UNPAUSE = "guardian_propose_unpause(byte[],byte[])void"
SET_PAUSER = "set_pauser(address,byte[],byte[])void"

PER_TX_CAP = 10_000_000
EPOCH_CAP = 10_000_000
WALLET_HOURLY_CAP = 10_000_000
EPOCH_LENGTH = 3_600
TIMELOCK = 4
THRESHOLD = 2
VAULT_SCHEMA_INTS = 31
VOI_SCHEMA_INTS = 32
SCHEMA_BYTES = 7
TRANSFER_TTL = 3_600
WALLET_BUCKET_BOX_MBR = 2_500 + 400 * (1 + 32 + 16)
TRANSFER_BOX_MBR = 38_100 + WALLET_BUCKET_BOX_MBR
CLAIM_BOX_MBR = 25_800 + WALLET_BUCKET_BOX_MBR
FLAG_BOX_MBR = 2_500 + 400 * (1 + 32 + 8 + 64)
CLAIM_PAYMENT = 80_000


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


def _ensure_account(client, dispenser_sk: str, addr: str, amount: int = 20_000_000) -> None:
    try:
        info = client.account_info(addr)
        if int(info.get("amount", 0)) >= 1_000_000:
            return
    except Exception:
        pass
    fund(client, dispenser_sk, addr, amount)


def _deploy_env(
    client,
    voi_client,
    dispenser,
    voi_dispenser,
    *,
    per_tx_cap: int = PER_TX_CAP,
    epoch_cap: int = EPOCH_CAP,
    epoch_length: int = EPOCH_LENGTH,
    user_usdc: int = 80_000_000,
):
    algo_gh = genesis_hash(client)
    voi_gh = genesis_hash(voi_client)
    assert algo_gh != voi_gh
    guardians = make_guardians(3)
    deployer_addr, deployer_sk = new_account(client, dispenser["sk"], 50_000_000)
    user_addr, user_sk = new_account(client, dispenser["sk"], 30_000_000)
    pauser_addr, pauser_sk = new_account(client, dispenser["sk"], 10_000_000)
    recovery_addr, recovery_sk = new_account(client, dispenser["sk"], 10_000_000)
    _ensure_account(voi_client, voi_dispenser["sk"], recovery_addr, 10_000_000)
    _ensure_account(voi_client, voi_dispenser["sk"], deployer_addr, 50_000_000)
    _ensure_account(voi_client, voi_dispenser["sk"], user_addr, 30_000_000)
    _ensure_account(voi_client, voi_dispenser["sk"], pauser_addr, 10_000_000)
    # The deployer plays Circle: it can freeze and claw back this USDC.
    usdc = create_usdc(client, deployer_sk, freeze=deployer_addr, clawback=deployer_addr)
    opt_in(client, user_sk, usdc)
    transfer_asset(client, deployer_sk, user_addr, usdc, user_usdc)

    vault = deploy_app(
        client,
        deployer_sk,
        "AlgorandUsdcVault",
        VAULT_SCHEMA_INTS,
        SCHEMA_BYTES,
        _create_args(
            VAULT_CREATE,
            usdc,
            algo_gh,
            voi_gh,
            pauser_addr,
            recovery_addr,
            per_tx_cap=per_tx_cap,
            epoch_cap=epoch_cap,
            epoch_length=epoch_length,
        ),
    )
    voi = deploy_app(
        voi_client,
        deployer_sk,
        "VoiUsdcBridge",
        VOI_SCHEMA_INTS,
        SCHEMA_BYTES,
        _create_args(
            VOI_CREATE,
            usdc,
            voi_gh,
            algo_gh,
            pauser_addr,
            recovery_addr,
            per_tx_cap=per_tx_cap,
            epoch_cap=epoch_cap,
            epoch_length=epoch_length,
        ),
    )
    fund(client, dispenser["sk"], vault.address, 20_000_000)
    fund(voi_client, voi_dispenser["sk"], voi.address, 20_000_000)

    call_app(
        client,
        deployer_sk,
        vault,
        VAULT_BOOTSTRAP,
        [0, usdc, guardians.pubkeys, THRESHOLD, sign_acceptances(guardians, client, vault.app_id, THRESHOLD)],
        boxes=[b"G"],
        foreign_assets=[usdc],
        extra_txns=[payment(client, deployer_sk, vault.address, 500_000)],
        fee=50_000,
    )
    boot = call_app(
        voi_client,
        deployer_sk,
        voi,
        VOI_BOOTSTRAP,
        [0, guardians.pubkeys, THRESHOLD, sign_acceptances(guardians, voi_client, voi.app_id, THRESHOLD)],
        boxes=[b"G"],
        fee=50_000,
        extra_txns=[payment(voi_client, deployer_sk, voi.address, 600_000)],
    )
    bridged = decode_uint64_return(boot)
    opt_in(voi_client, user_sk, bridged)
    call_app(client, deployer_sk, vault, "set_peer_app(uint64)void", [voi.app_id])
    call_app(voi_client, deployer_sk, voi, "set_peer_app(uint64)void", [vault.app_id])
    return {
        "client": client,
        "voi_client": voi_client,
        "algo_gh": algo_gh,
        "voi_gh": voi_gh,
        "gh": algo_gh,
        "guardians": guardians,
        "deployer_addr": deployer_addr,
        "deployer_sk": deployer_sk,
        "user_addr": user_addr,
        "user_sk": user_sk,
        "pauser_addr": pauser_addr,
        "pauser_sk": pauser_sk,
        "recovery_addr": recovery_addr,
        "recovery_sk": recovery_sk,
        "usdc": usdc,
        "bridged": bridged,
        "vault": vault,
        "voi": voi,
        "dispenser_sk": dispenser["sk"],
        "voi_dispenser_sk": voi_dispenser["sk"],
        "per_tx_cap": per_tx_cap,
        "epoch_cap": epoch_cap,
        "epoch_length": epoch_length,
    }


@pytest.fixture
def env(client, voi_client, dispenser, voi_dispenser):
    return _deploy_env(client, voi_client, dispenser, voi_dispenser)


def _create_args(
    sig: str,
    usdc: int,
    local_gh: bytes,
    peer_gh: bytes,
    pauser: str,
    recovery: str = ZERO_ADDRESS,
    *,
    per_tx_cap: int = PER_TX_CAP,
    epoch_cap: int = EPOCH_CAP,
    epoch_length: int = EPOCH_LENGTH,
) -> list[bytes]:
    from tests.support import abi_args

    return abi_args(
        sig,
        [usdc, local_gh, peer_gh, pauser, per_tx_cap, epoch_cap, epoch_length, TIMELOCK, TRANSFER_TTL, recovery],
    )


def account_address(sk: str) -> str:
    return account.address_from_private_key(sk)


def other_user(env, usdc_amount: int = 40_000_000) -> tuple[str, str]:
    addr, sk = new_account(env["client"], env["dispenser_sk"], 30_000_000)
    _ensure_account(env["voi_client"], env["voi_dispenser_sk"], addr, 30_000_000)
    opt_in(env["client"], sk, env["usdc"])
    opt_in(env["voi_client"], sk, env["bridged"])
    transfer_asset(env["client"], env["deployer_sk"], addr, env["usdc"], usdc_amount)
    return addr, sk


def lock_and_mint(env, amount: int) -> int:
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    mint_locked(env, nonce, transfer_amount(env["vault"], nonce))
    return nonce


def leaky_refilled(elapsed: int, epoch_cap: int, epoch_length: int) -> int:
    return (elapsed * epoch_cap) // epoch_length


def leaky_available(env, at_ts: int) -> int:
    epoch_cap = env["epoch_cap"]
    epoch_length = env["epoch_length"]
    used = env["voi"].global_uint("epoch_outflow")
    last_ts = env["voi"].global_uint("epoch_start")
    if used == 0:
        return epoch_cap
    elapsed = at_ts - last_ts
    if elapsed >= epoch_length:
        return epoch_cap
    refilled = leaky_refilled(elapsed, epoch_cap, epoch_length)
    remaining_used = 0 if refilled >= used else used - refilled
    return epoch_cap - remaining_used


def fill_bucket(env) -> None:
    """Spend current capacity up to epoch_cap, without consuming later linear refill."""
    per_tx_cap = env["per_tx_cap"]
    epoch_cap = env["epoch_cap"]
    epoch_length = env["epoch_length"]
    for i in range(8):
        used = env["voi"].global_uint("epoch_outflow")
        last_ts = env["voi"].global_uint("epoch_start")
        next_ts = latest_timestamp(env["voi_client"])
        elapsed = 0 if used == 0 else next_ts - last_ts
        if used == epoch_cap and elapsed < epoch_length:
            break
        available = leaky_available(env, next_ts)
        if available <= 0:
            break
        max_net = net_of(per_tx_cap)
        target_net = min(available, max_net)
        if target_net <= 0:
            break
        # A max lock consumes the sender's hourly wallet bucket, so later fills
        # use a fresh wallet while still counting against the global mint bucket.
        if i == 0:
            lock_and_mint(env, gross_for_net(target_net))
        else:
            filler_addr, filler_sk = other_user(env)
            nonce = decode_uint64_return(
                lock_usdc(
                    env,
                    gross_for_net(target_net),
                    recipient=filler_addr,
                    user_sk=filler_sk,
                )
            )
            mint_locked(env, nonce, target_net, recipient=filler_addr)
    assert env["voi"].global_uint("epoch_outflow") == epoch_cap


def lock_usdc(env, amount: int, recipient: str | None = None, user_sk: str | None = None, **axfer_kwargs):
    client = env["client"]
    user_sk = user_sk or env["user_sk"]
    user_addr = account_address(user_sk)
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
        [0, 0, recipient or user_addr],
        foreign_assets=[env["usdc"]],
        extra_txns=[payment(client, user_sk, vault.address, TRANSFER_BOX_MBR), deposit],
        accounts=[recipient or user_addr],
        boxes=lock_boxes(vault, user_addr, recipient or user_addr),
    )


def mint_locked(env, nonce: int, amount: int, recipient: str | None = None, **overrides):
    client = env["voi_client"]
    recipient = recipient or env["user_addr"]
    deadline = overrides.pop("deadline", None) or transfer_deadline(env["vault"], nonce)
    src_chain = overrides.pop("src_chain", env["algo_gh"])
    dst_chain = overrides.pop("dst_chain", env["voi_gh"])
    src_app = overrides.pop("src_app", env["vault"].app_id)
    dst_app = overrides.pop("dst_app", env["voi"].app_id)
    asset_id = overrides.pop("asset_id", env["usdc"])
    signed_recipient = overrides.pop("signed_recipient", recipient)
    signed_amount = overrides.pop("signed_amount", amount)
    indices = overrides.pop("indices", [0, 1])
    guardian_epoch = overrides.pop("guardian_epoch", env["voi"].global_uint("guardian_epoch"))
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
        deadline=deadline,
        guardian_epoch=guardian_epoch,
        indices=indices,
    )
    if "indices_override" in overrides:
        idx = overrides.pop("indices_override")
    if "sigs_override" in overrides:
        sigs = overrides.pop("sigs_override")
    pay = overrides.pop("pay", payment(client, env["user_sk"], env["voi"].address, CLAIM_PAYMENT))
    return call_app(
        client,
        env["user_sk"],
        env["voi"],
        MINT,
        [0, src_app, nonce, recipient, amount, deadline, idx, sigs],
        boxes=claim_boxes(digest, src_app, nonce, recipient),
        foreign_assets=[env["bridged"]],
        accounts=[recipient],
        extra_txns=[pay],
        **overrides,
    )


def burn_bridged(env, amount: int, recipient: str | None = None):
    client = env["voi_client"]
    deposit = axfer(client, env["user_sk"], env["voi"].address, amount, env["bridged"])
    return call_app(
        client,
        env["user_sk"],
        env["voi"],
        BURN,
        [0, 0, recipient or env["user_addr"]],
        foreign_assets=[env["bridged"]],
        extra_txns=[payment(client, env["user_sk"], env["voi"].address, TRANSFER_BOX_MBR), deposit],
        accounts=[recipient or env["user_addr"]],
        boxes=lock_boxes(env["voi"], env["user_addr"], recipient or env["user_addr"]),
    )


def release_burned(env, nonce: int, amount: int, recipient: str | None = None, **overrides):
    client = env["client"]
    recipient = recipient or env["user_addr"]
    deadline = overrides.pop("deadline", None) or transfer_deadline(env["voi"], nonce)
    src_app = overrides.pop("src_app", env["voi"].app_id)
    digest, idx, sigs = sign_transfer(
        env["guardians"],
        src_chain=overrides.pop("src_chain", env["voi_gh"]),
        dst_chain=overrides.pop("dst_chain", env["algo_gh"]),
        src_app=src_app,
        dst_app=overrides.pop("dst_app", env["vault"].app_id),
        nonce=nonce,
        asset_id=overrides.pop("asset_id", env["usdc"]),
        recipient=overrides.pop("signed_recipient", recipient),
        amount=overrides.pop("signed_amount", amount),
        deadline=deadline,
        guardian_epoch=overrides.pop("guardian_epoch", env["vault"].global_uint("guardian_epoch")),
        indices=overrides.pop("indices", [0, 1]),
    )
    pay = overrides.pop("pay", payment(client, env["user_sk"], env["vault"].address, CLAIM_PAYMENT))
    return call_app(
        client,
        env["user_sk"],
        env["vault"],
        RELEASE,
        [0, src_app, nonce, recipient, amount, deadline, idx, sigs],
        boxes=claim_boxes(digest, src_app, nonce, recipient),
        foreign_assets=[env["usdc"]],
        accounts=[recipient],
        extra_txns=[pay],
        **overrides,
    )


def propose_rotation(env, app: BridgeApp, client, new_guardians, expiry: int | None = None, guardians=None):
    guardians = guardians or env["guardians"]
    expiry = expiry or client.status()["last-round"] + 200
    extra = rotate_extra(
        rotation_nonce=app.global_uint("rotation_nonce"),
        expiry_round=expiry,
        new_guardian_keys=new_guardians.pubkeys,
        new_threshold=THRESHOLD,
    )
    ridx, rsigs = sign_admin(
        guardians,
        action=MSG_ROTATE,
        genesis=genesis_hash(client),
        app_id=app.app_id,
        extra=extra,
        guardian_epoch=app.global_uint("guardian_epoch"),
    )
    return call_app(
        client,
        env["user_sk"],
        app,
        PROPOSE_ROTATION,
        [0, new_guardians.pubkeys, THRESHOLD, expiry, ridx, rsigs],
        boxes=[b"G", b"P"],
        extra_txns=[payment(client, env["user_sk"], app.address, 80_000)],
    ), ridx, rsigs, expiry


def test_end_to_end_onramp_and_offramp(env):
    client = env["client"]
    voi_client = env["voi_client"]
    amount = 500_000
    minted = net_of(amount)
    before_user = asset_balance(client, env["user_addr"], env["usdc"])
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    assert env["vault"].global_uint("total_locked") == minted
    mint_locked(env, nonce, minted)
    assert env["voi"].global_uint("total_minted") == minted
    assert asset_balance(voi_client, env["user_addr"], env["bridged"]) == minted
    assert asset_balance(client, env["vault"].address, env["usdc"]) >= amount

    burn = burn_bridged(env, minted)
    burn_nonce = decode_uint64_return(burn)
    released = net_of(minted)
    assert env["voi"].global_uint("total_minted") == minted - released
    release_burned(env, burn_nonce, released)
    assert env["vault"].global_uint("total_locked") == minted - released
    assert asset_balance(client, env["user_addr"], env["usdc"]) == before_user - amount + released
    assert asset_balance(voi_client, env["user_addr"], env["bridged"]) == 0


def test_replay_of_claimed_mint_and_release_fails(env):
    amount = 250_000
    minted = net_of(amount)
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    mint_locked(env, nonce, minted)
    expect_fail(lambda: mint_locked(env, nonce, minted), "already consumed")

    burn = burn_bridged(env, minted)
    burn_nonce = decode_uint64_return(burn)
    released = transfer_amount(env["voi"], burn_nonce)
    release_burned(env, burn_nonce, released)
    expect_fail(lambda: release_burned(env, burn_nonce, released), "already consumed")


def test_replay_with_different_note_still_fails(env):
    amount = 200_000
    minted = net_of(amount)
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    mint_locked(env, nonce, minted)
    expect_fail(lambda: mint_locked(env, nonce, minted, note=b"reencoded-proof"), "already consumed")


def test_duplicate_guardian_index_rejected(env):
    amount = 150_000
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    digest, idx, sigs = sign_transfer(
        env["guardians"],
        src_chain=env["algo_gh"],
        dst_chain=env["voi_gh"],
        src_app=env["vault"].app_id,
        dst_app=env["voi"].app_id,
        nonce=nonce,
        asset_id=env["usdc"],
        recipient=env["user_addr"],
        amount=net_of(amount),
        deadline=transfer_deadline(env["vault"], nonce),
        guardian_epoch=env["voi"].global_uint("guardian_epoch"),
        indices=[0],
    )
    dup_idx = bytes([0, 0])
    dup_sigs = sigs + sigs
    expect_fail(
        lambda: mint_locked(
            env,
            nonce,
            net_of(amount),
            indices_override=dup_idx,
            sigs_override=dup_sigs,
        ),
        "strictly ascending",
    )


def test_wrong_genesis_app_expiry_recipient_amount_and_threshold_fail(env):
    amount = 180_000
    minted = net_of(amount)
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    expect_fail(lambda: mint_locked(env, nonce, minted, src_chain=b"\x99" * 32), "invalid guardian signature", "VoiUsdcBridge")
    expect_fail(lambda: mint_locked(env, nonce, minted, dst_app=env["voi"].app_id + 99), "invalid guardian signature", "VoiUsdcBridge")
    expect_fail(lambda: mint_locked(env, nonce, minted, src_app=env["vault"].app_id + 7), "wrong source app id", "VoiUsdcBridge")
    expect_fail(lambda: mint_locked(env, nonce, minted, deadline=1), "attestation expired")
    other, other_sk = new_account(env["voi_client"], env["voi_dispenser_sk"])
    expect_fail(
        lambda: mint_locked(env, nonce, minted, recipient=other, signed_recipient=env["user_addr"]),
        "invalid guardian signature",
    )
    expect_fail(
        lambda: mint_locked(env, nonce, minted, signed_amount=minted + 1),
        "invalid guardian signature",
    )
    expect_fail(lambda: mint_locked(env, nonce, minted, indices=[0]), "below threshold")
    mint_locked(env, nonce, minted)
    _ = other_sk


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
            [0, 0, env["user_addr"]],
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
            [0, 0, closer],
            foreign_assets=[env["usdc"]],
            extra_txns=[payment(env["client"], closer_sk, env["vault"].address, TRANSFER_BOX_MBR), deposit],
            accounts=[closer],
            boxes=lock_boxes(env["vault"], closer, closer),
        )

    expect_fail(close_lock, "asset_close_to", "AlgorandUsdcVault")
    expect_fail(lambda: lock_usdc(env, amount, rekey_to=env["pauser_addr"]))
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            env["vault"],
            LOCK,
            [0, 0, env["user_addr"]],
            foreign_assets=[env["usdc"]],
            extra_txns=[
                payment(client, env["user_sk"], env["vault"].address, TRANSFER_BOX_MBR),
                axfer(client, env["user_sk"], env["vault"].address, amount, env["usdc"]),
            ],
            boxes=lock_boxes(env["vault"], env["user_addr"], env["user_addr"]),
            accounts=[env["user_addr"]],
            rekey_to=env["pauser_addr"],
        ),
        "rekey",
        "AlgorandUsdcVault",
    )
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    closer_algo, closer_algo_sk = new_account(env["voi_client"], env["voi_dispenser_sk"], 2_000_000)
    bad_pay = payment(
        env["voi_client"],
        closer_algo_sk,
        env["voi"].address,
        CLAIM_PAYMENT,
        fee=400_000,
        close_remainder_to=env["pauser_addr"],
    )

    def close_mint():
        deadline = transfer_deadline(env["vault"], nonce)
        digest, idx, sigs = sign_transfer(
            env["guardians"],
            src_chain=env["algo_gh"],
            dst_chain=env["voi_gh"],
            src_app=env["vault"].app_id,
            dst_app=env["voi"].app_id,
            nonce=nonce,
            asset_id=env["usdc"],
            recipient=env["user_addr"],
            amount=net_of(amount),
            deadline=deadline,
            guardian_epoch=env["voi"].global_uint("guardian_epoch"),
        )
        return call_app(
            env["voi_client"],
            closer_algo_sk,
            env["voi"],
            MINT,
            [0, env["vault"].app_id, nonce, env["user_addr"], net_of(amount), deadline, idx, sigs],
            boxes=claim_boxes(digest, env["vault"].app_id, nonce, env["user_addr"]),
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
            net_of(amount),
            pay=payment(
                env["voi_client"],
                env["user_sk"],
                env["voi"].address,
                CLAIM_PAYMENT,
                rekey_to=env["pauser_addr"],
            ),
        )
    )
    expect_fail(
        lambda: mint_locked(env, nonce, net_of(amount), rekey_to=env["pauser_addr"]),
        "rekey",
        "VoiUsdcBridge",
    )
    mint_locked(env, nonce, net_of(amount))


def test_rate_limit_pause_unpause_rotation_and_supply(env):
    client = env["client"]
    voi_client = env["voi_client"]
    expect_fail(lambda: lock_usdc(env, PER_TX_CAP + 1), "per-transaction cap")
    freeze_time([client, voi_client])
    mint_locked_ok = lock_usdc(env, PER_TX_CAP)
    nonce_ok = decode_uint64_return(mint_locked_ok)
    minted_cap = net_of(PER_TX_CAP)
    mint_locked(env, nonce_ok, minted_cap)
    assert env["voi"].global_uint("total_minted") == minted_cap
    assert env["vault"].global_uint("total_locked") == minted_cap

    expect_fail(lambda: lock_usdc(env, 200_000), "wallet hourly")
    other_addr, other_sk = other_user(env)
    lock3 = lock_usdc(env, PER_TX_CAP, recipient=other_addr, user_sk=other_sk)
    nonce3 = decode_uint64_return(lock3)
    expect_fail(lambda: mint_locked(env, nonce3, minted_cap, recipient=other_addr), "epoch rate limit")
    unfreeze_time([client, voi_client])

    call_app(client, env["pauser_sk"], env["vault"], "pause()void", [])
    call_app(voi_client, env["pauser_sk"], env["voi"], "pause()void", [])
    expect_fail(lambda: lock_usdc(env, 10), "paused")
    expect_fail(lambda: mint_locked(env, nonce3, minted_cap, recipient=other_addr), "paused")
    call_app(client, env["pauser_sk"], env["vault"], "propose_unpause()void", [])
    ready = env["vault"].global_uint("unpause_ready_round")
    idx, sigs = sign_admin(
        env["guardians"],
        action=MSG_UNPAUSE,
        genesis=env["algo_gh"],
        app_id=env["vault"].app_id,
        extra=ready.to_bytes(8, "big"),
        guardian_epoch=env["vault"].global_uint("guardian_epoch"),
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
            foreign_assets=[env["usdc"]],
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
        foreign_assets=[env["usdc"]],
    )
    call_app(voi_client, env["pauser_sk"], env["voi"], "propose_unpause()void", [])
    voi_ready = env["voi"].global_uint("unpause_ready_round")
    vidx, vsigs = sign_admin(
        env["guardians"],
        action=MSG_UNPAUSE,
        genesis=env["voi_gh"],
        app_id=env["voi"].app_id,
        extra=voi_ready.to_bytes(8, "big"),
        guardian_epoch=env["voi"].global_uint("guardian_epoch"),
        indices=[0, 1, 2],
    )
    advance_rounds(voi_client, env["user_sk"], TIMELOCK + 1)
    call_app(
        voi_client,
        env["user_sk"],
        env["voi"],
        "execute_unpause(byte[],byte[])void",
        [vidx, vsigs],
        boxes=[b"G"],
    )
    assert env["vault"].global_uint("paused") == 0
    assert env["voi"].global_uint("paused") == 0

    # After at least epoch_length seconds the leaky bucket is empty again.
    advance_time([client, voi_client], env["user_sk"], EPOCH_LENGTH)
    mint_locked(env, nonce3, minted_cap, recipient=other_addr)

    new_guardians = make_guardians(3)
    propose_rotation(env, env["vault"], client, new_guardians)
    pending_ready = env["vault"].global_uint("pending_ready_round")
    pending_keys = new_guardians.pubkeys
    extra = cancel_rotate_extra(
        rotation_nonce=env["vault"].global_uint("rotation_nonce"),
        pending_ready_round=pending_ready,
        pending_guardian_keys=pending_keys,
    )
    cidx, csigs = sign_admin(
        env["guardians"],
        action=MSG_CANCEL_ROTATE,
        genesis=env["algo_gh"],
        app_id=env["vault"].app_id,
        extra=extra,
        guardian_epoch=env["vault"].global_uint("guardian_epoch"),
    )
    call_app(
        client,
        env["user_sk"],
        env["vault"],
        CANCEL_ROTATION,
        [cidx, csigs],
        boxes=[b"G", b"P"],
    )
    propose_rotation(env, env["vault"], client, new_guardians)
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            env["vault"],
            EXECUTE_ROTATION,
            [0, accept_pending(new_guardians, env["vault"])],
            extra_txns=[payment(client, env["user_sk"], env["vault"].address, 0)],
            boxes=[b"G", b"P"],
        ),
        "timelock",
    )
    advance_rounds(client, env["user_sk"], TIMELOCK + 1)
    call_app(
        client,
        env["user_sk"],
        env["vault"],
        EXECUTE_ROTATION,
        [0, accept_pending(new_guardians, env["vault"])],
        extra_txns=[payment(client, env["user_sk"], env["vault"].address, 0)],
        boxes=[b"G", b"P"],
    )

    assert env["vault"].global_uint("total_locked") == env["voi"].global_uint("total_minted")
    vault_usdc = asset_balance(client, env["vault"].address, env["usdc"])
    assert vault_usdc >= env["vault"].global_uint("total_locked")
    circulating = asset_balance(voi_client, env["user_addr"], env["bridged"]) + asset_balance(
        voi_client, other_addr, env["bridged"]
    )
    assert circulating == env["voi"].global_uint("total_minted")


def test_update_and_delete_are_rejected(env):
    from algosdk.transaction import ApplicationCallTxn
    from tests.support import send

    client = env["client"]
    sp = client.suggested_params()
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


def test_mb01_direct_donation_does_not_brick_bridge(env):
    amount = 300_000
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    mint_locked(env, nonce, net_of(amount))
    transfer_asset(env["voi_client"], env["user_sk"], env["voi"].address, env["bridged"], 1)
    transfer_asset(env["client"], env["user_sk"], env["vault"].address, env["usdc"], 1)

    lock2 = lock_usdc(env, 250_000)
    nonce2 = decode_uint64_return(lock2)
    mint_locked(env, nonce2, net_of(250_000))
    burn = burn_bridged(env, 150_000)
    burn_nonce = decode_uint64_return(burn)
    release_burned(env, burn_nonce, net_of(150_000))
    circulating = asset_balance(env["voi_client"], env["user_addr"], env["bridged"])
    assert circulating <= env["voi"].global_uint("total_minted")
    assert asset_balance(env["client"], env["vault"].address, env["usdc"]) >= env["vault"].global_uint("total_locked")


def test_mb02_pre_bootstrap_zero_sig_rotation_rejected(client, dispenser):
    algo_gh = genesis_hash(client)
    peer_gh = b"\x42" * 32
    guardians = make_guardians(3)
    attacker = make_guardians(3)
    deployer_addr, deployer_sk = new_account(client, dispenser["sk"], 20_000_000)
    pauser_addr, _ = new_account(client, dispenser["sk"], 2_000_000)
    usdc = create_usdc(client, deployer_sk)
    vault = deploy_app(
        client,
        deployer_sk,
        "AlgorandUsdcVault",
        VAULT_SCHEMA_INTS,
        SCHEMA_BYTES,
        _create_args(VAULT_CREATE, usdc, algo_gh, peer_gh, pauser_addr),
    )
    fund(client, dispenser["sk"], vault.address, 2_000_000)
    expect_fail(
        lambda: call_app(
            client,
            deployer_sk,
            vault,
            PROPOSE_ROTATION,
            [0, attacker.pubkeys, THRESHOLD, client.status()["last-round"] + 50, b"", b""],
            boxes=[b"G", b"P"],
            extra_txns=[payment(client, deployer_sk, vault.address, 80_000)],
        ),
        "not bootstrapped",
        "AlgorandUsdcVault",
    )
    call_app(
        client,
        deployer_sk,
        vault,
        VAULT_BOOTSTRAP,
        [0, usdc, guardians.pubkeys, THRESHOLD, sign_acceptances(guardians, client, vault.app_id, THRESHOLD)],
        boxes=[b"G"],
        foreign_assets=[usdc],
        extra_txns=[payment(client, deployer_sk, vault.address, 500_000)],
        fee=50_000,
    )
    assert vault.global_uint("bootstrapped") == 1
    assert vault.global_uint("pending_ready_round") == 0
    _ = deployer_addr


def test_mb03_cancelled_and_historical_rotation_cannot_replay(env):
    client = env["client"]
    vault = env["vault"]
    first = make_guardians(3)
    _, ridx, rsigs, expiry = propose_rotation(env, vault, client, first)
    pending_ready = vault.global_uint("pending_ready_round")
    extra = cancel_rotate_extra(
        rotation_nonce=vault.global_uint("rotation_nonce"),
        pending_ready_round=pending_ready,
        pending_guardian_keys=first.pubkeys,
    )
    cidx, csigs = sign_admin(
        env["guardians"],
        action=MSG_CANCEL_ROTATE,
        genesis=env["algo_gh"],
        app_id=vault.app_id,
        extra=extra,
        guardian_epoch=vault.global_uint("guardian_epoch"),
    )
    call_app(client, env["user_sk"], vault, CANCEL_ROTATION, [cidx, csigs], boxes=[b"G", b"P"])
    nonce_after_cancel = vault.global_uint("rotation_nonce")
    assert nonce_after_cancel == 1
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            vault,
            PROPOSE_ROTATION,
            [0, first.pubkeys, THRESHOLD, expiry, ridx, rsigs],
            boxes=[b"G", b"P"],
            extra_txns=[payment(client, env["user_sk"], vault.address, 80_000)],
        ),
        "invalid guardian signature",
        "AlgorandUsdcVault",
    )

    second = make_guardians(3)
    propose_rotation(env, vault, client, second)
    advance_rounds(client, env["user_sk"], TIMELOCK + 1)
    call_app(
        client,
        env["user_sk"],
        vault,
        EXECUTE_ROTATION,
        [0, accept_pending(second, vault)],
        extra_txns=[payment(client, env["user_sk"], vault.address, 0)],
        boxes=[b"G", b"P"],
    )
    assert vault.global_uint("guardian_epoch") == 1
    historical = make_guardians(3)
    expiry2 = client.status()["last-round"] + 200
    stale_extra = rotate_extra(
        rotation_nonce=0,
        expiry_round=expiry2,
        new_guardian_keys=historical.pubkeys,
        new_threshold=THRESHOLD,
    )
    sidx, ssigs = sign_admin(
        second,
        action=MSG_ROTATE,
        genesis=env["algo_gh"],
        app_id=vault.app_id,
        extra=stale_extra,
        guardian_epoch=0,
    )
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            vault,
            PROPOSE_ROTATION,
            [0, historical.pubkeys, THRESHOLD, expiry2, sidx, ssigs],
            boxes=[b"G", b"P"],
            extra_txns=[payment(client, env["user_sk"], vault.address, 80_000)],
        ),
        "invalid guardian signature",
        "AlgorandUsdcVault",
    )


def test_mb04_over_cap_lock_and_burn_rejected(env):
    expect_fail(lambda: lock_usdc(env, PER_TX_CAP + 1), "per-transaction cap")
    freeze_time([env["client"], env["voi_client"]])
    lock = lock_usdc(env, PER_TX_CAP)
    nonce = decode_uint64_return(lock)
    mint_locked(env, nonce, net_of(PER_TX_CAP))
    expect_fail(lambda: lock_usdc(env, 200_000), "wallet hourly")
    unfreeze_time([env["client"], env["voi_client"]])
    advance_time([env["client"], env["voi_client"]], env["user_sk"], EPOCH_LENGTH)
    lock_and_mint(env, PER_TX_CAP)
    expect_fail(lambda: burn_bridged(env, PER_TX_CAP + 1), "per-transaction cap")
    assert env["vault"].global_uint("per_tx_cap") == PER_TX_CAP
    assert env["voi"].global_uint("per_tx_cap") == PER_TX_CAP
    cap = call_app(env["client"], env["user_sk"], env["vault"], "get_per_tx_cap()uint64", [])
    assert decode_uint64_return(cap) == PER_TX_CAP


def test_mb05_guardian_recovery_when_pauser_hostile(env):
    client = env["client"]
    vault = env["vault"]
    call_app(client, env["pauser_sk"], vault, "pause()void", [])
    expect_fail(lambda: lock_usdc(env, 10), "paused")
    idx, sigs = sign_admin(
        env["guardians"],
        action=MSG_GUARDIAN_PROPOSE_UNPAUSE,
        genesis=env["algo_gh"],
        app_id=vault.app_id,
        extra=vault.global_uint("admin_nonce").to_bytes(8, "big"),
        guardian_epoch=vault.global_uint("guardian_epoch"),
        indices=[0, 1, 2],
    )
    call_app(
        client,
        env["user_sk"],
        vault,
        GUARDIAN_PROPOSE_UNPAUSE,
        [idx, sigs],
        boxes=[b"G"],
    )
    expect_fail(
        lambda: call_app(client, env["pauser_sk"], vault, "propose_unpause()void", []),
        "unpause already proposed",
        "AlgorandUsdcVault",
    )
    ready = vault.global_uint("unpause_ready_round")
    uidx, usigs = sign_admin(
        env["guardians"],
        action=MSG_UNPAUSE,
        genesis=env["algo_gh"],
        app_id=vault.app_id,
        extra=ready.to_bytes(8, "big"),
        guardian_epoch=vault.global_uint("guardian_epoch"),
        indices=[0, 1, 2],
    )
    advance_rounds(client, env["user_sk"], TIMELOCK + 1)
    call_app(
        client,
        env["user_sk"],
        vault,
        "execute_unpause(byte[],byte[])void",
        [uidx, usigs],
        boxes=[b"G"],
        foreign_assets=[env["usdc"]],
    )
    assert vault.global_uint("paused") == 0

    new_pauser, new_pauser_sk = new_account(client, env["dispenser_sk"], 2_000_000)
    pidx, psigs = sign_admin(
        env["guardians"],
        action=MSG_SET_PAUSER,
        genesis=env["algo_gh"],
        app_id=vault.app_id,
        extra=set_account_extra(admin_nonce=vault.global_uint("admin_nonce"), address=new_pauser),
        guardian_epoch=vault.global_uint("guardian_epoch"),
    )
    call_app(
        client,
        env["user_sk"],
        vault,
        SET_PAUSER,
        [new_pauser, pidx, psigs],
        boxes=[b"G"],
        accounts=[new_pauser],
    )
    call_app(client, new_pauser_sk, vault, "pause()void", [])
    expect_fail(lambda: call_app(client, env["pauser_sk"], vault, "pause()void", []), "only pauser")
    lock_fail_paused = True
    expect_fail(lambda: lock_usdc(env, 10), "paused")
    _ = lock_fail_paused


def test_mb06_rotation_invalidates_inflight_attestations(env):
    amount = 210_000
    minted = net_of(amount)
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    stale_epoch = env["voi"].global_uint("guardian_epoch")
    new_guardians = make_guardians(3)
    propose_rotation(env, env["voi"], env["voi_client"], new_guardians)
    advance_rounds(env["voi_client"], env["user_sk"], TIMELOCK + 1)
    call_app(
        env["voi_client"],
        env["user_sk"],
        env["voi"],
        EXECUTE_ROTATION,
        [0, accept_pending(new_guardians, env["voi"])],
        extra_txns=[payment(env["voi_client"], env["user_sk"], env["voi"].address, 0)],
        boxes=[b"G", b"P"],
    )
    expect_fail(
        lambda: mint_locked(env, nonce, minted, guardian_epoch=stale_epoch),
        "invalid guardian signature",
        "VoiUsdcBridge",
    )
    env["guardians"] = new_guardians
    mint_locked(env, nonce, minted)


def test_mb07_rotation_mbr_and_bootstrap_min_balance(env):
    client = env["client"]
    vault = env["vault"]
    new_guardians = make_guardians(3)
    expiry = client.status()["last-round"] + 200
    extra = rotate_extra(
        rotation_nonce=vault.global_uint("rotation_nonce"),
        expiry_round=expiry,
        new_guardian_keys=new_guardians.pubkeys,
        new_threshold=THRESHOLD,
    )
    ridx, rsigs = sign_admin(
        env["guardians"],
        action=MSG_ROTATE,
        genesis=env["algo_gh"],
        app_id=vault.app_id,
        extra=extra,
        guardian_epoch=vault.global_uint("guardian_epoch"),
    )
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            vault,
            PROPOSE_ROTATION,
            [0, new_guardians.pubkeys, THRESHOLD, expiry, ridx, rsigs],
            boxes=[b"G", b"P"],
            extra_txns=[payment(client, env["user_sk"], vault.address, 1)],
        ),
        "insufficient rotation propose MBR",
        "AlgorandUsdcVault",
    )
    propose_rotation(env, vault, client, new_guardians)
    advance_rounds(client, env["user_sk"], TIMELOCK + 1)
    call_app(
        client,
        env["user_sk"],
        vault,
        EXECUTE_ROTATION,
        [0, accept_pending(new_guardians, vault)],
        extra_txns=[payment(client, env["user_sk"], vault.address, 0)],
        boxes=[b"G", b"P"],
    )


def test_mb08_cancel_rotation_same_round_replay_fails(env):
    client = env["client"]
    vault = env["vault"]
    first = make_guardians(3)
    propose_rotation(env, vault, client, first)
    pending_ready = vault.global_uint("pending_ready_round")
    extra = cancel_rotate_extra(
        rotation_nonce=vault.global_uint("rotation_nonce"),
        pending_ready_round=pending_ready,
        pending_guardian_keys=first.pubkeys,
    )
    cidx, csigs = sign_admin(
        env["guardians"],
        action=MSG_CANCEL_ROTATE,
        genesis=env["algo_gh"],
        app_id=vault.app_id,
        extra=extra,
        guardian_epoch=vault.global_uint("guardian_epoch"),
    )
    call_app(client, env["user_sk"], vault, CANCEL_ROTATION, [cidx, csigs], boxes=[b"G", b"P"])
    second = make_guardians(3)
    propose_rotation(env, vault, client, second)
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            vault,
            CANCEL_ROTATION,
            [cidx, csigs],
            boxes=[b"G", b"P"],
        ),
        "invalid guardian signature",
        "AlgorandUsdcVault",
    )


def test_mb09_clawback_asset_transfer_rejected(client, dispenser):
    algo_gh = genesis_hash(client)
    peer_gh = b"\x24" * 32
    guardians = make_guardians(3)
    deployer_addr, deployer_sk = new_account(client, dispenser["sk"], 30_000_000)
    user_addr, user_sk = new_account(client, dispenser["sk"], 10_000_000)
    pauser_addr, _ = new_account(client, dispenser["sk"], 2_000_000)
    usdc = create_usdc(client, deployer_sk, clawback=deployer_addr)
    opt_in(client, user_sk, usdc)
    transfer_asset(client, deployer_sk, user_addr, usdc, 1_000_000)
    vault = deploy_app(
        client,
        deployer_sk,
        "AlgorandUsdcVault",
        VAULT_SCHEMA_INTS,
        SCHEMA_BYTES,
        _create_args(VAULT_CREATE, usdc, algo_gh, peer_gh, pauser_addr),
    )
    fund(client, dispenser["sk"], vault.address, 2_000_000)
    call_app(
        client,
        deployer_sk,
        vault,
        VAULT_BOOTSTRAP,
        [0, usdc, guardians.pubkeys, THRESHOLD, sign_acceptances(guardians, client, vault.app_id, THRESHOLD)],
        boxes=[b"G"],
        foreign_assets=[usdc],
        extra_txns=[payment(client, deployer_sk, vault.address, 500_000)],
        fee=50_000,
    )
    call_app(client, deployer_sk, vault, "set_peer_app(uint64)void", [99])

    def clawback_lock():
        sp = client.suggested_params()
        claw = AssetTransferTxn(
            sender=deployer_addr,
            sp=sp,
            receiver=vault.address,
            amt=10_000,
            index=usdc,
            revocation_target=user_addr,
        )
        return call_app(
            client,
            deployer_sk,
            vault,
            LOCK,
            [0, 0, user_addr],
            foreign_assets=[usdc],
            extra_txns=[payment(client, deployer_sk, vault.address, TRANSFER_BOX_MBR), claw],
            boxes=lock_boxes(vault, deployer_addr, user_addr),
            accounts=[user_addr],
        )

    expect_fail(clawback_lock, "asset_sender", "AlgorandUsdcVault")


def test_mb10_transfer_digest_includes_message_type() -> None:
    from algosdk import account
    from bridge_lib.attestation import MSG_TRANSFER, encode_transfer

    _sk, recipient = account.generate_account()
    payload = encode_transfer(
        src_chain=b"\x11" * 32,
        dst_chain=b"\x22" * 32,
        src_app=1,
        dst_app=2,
        nonce=3,
        asset_id=4,
        recipient=recipient,
        amount=5,
        deadline=6,
        guardian_epoch=7,
    )
    assert payload[11:19] == MSG_TRANSFER.to_bytes(8, "big")
    assert payload[19:27] == (7).to_bytes(8, "big")


def test_mb12_create_rejects_identical_genesis_and_extreme_params(client, dispenser):
    algo_gh = genesis_hash(client)
    pauser_addr, _ = new_account(client, dispenser["sk"], 2_000_000)
    deployer_addr, deployer_sk = new_account(client, dispenser["sk"], 10_000_000)
    usdc = create_usdc(client, deployer_sk)
    from tests.support import abi_args

    expect_fail(
        lambda: deploy_app(
            client,
            deployer_sk,
            "AlgorandUsdcVault",
            VAULT_SCHEMA_INTS,
            SCHEMA_BYTES,
            abi_args(
                VAULT_CREATE,
                [usdc, algo_gh, algo_gh, pauser_addr, PER_TX_CAP, EPOCH_CAP, EPOCH_LENGTH, TIMELOCK, TRANSFER_TTL, ZERO_ADDRESS],
            ),
        ),
        "local and peer genesis must differ",
        "AlgorandUsdcVault",
    )
    expect_fail(
        lambda: deploy_app(
            client,
            deployer_sk,
            "AlgorandUsdcVault",
            VAULT_SCHEMA_INTS,
            SCHEMA_BYTES,
            abi_args(
                VAULT_CREATE,
                [usdc, algo_gh, b"\x11" * 32, pauser_addr, PER_TX_CAP, EPOCH_CAP, 2_000_000, TIMELOCK, TRANSFER_TTL, ZERO_ADDRESS],
            ),
        ),
        "epoch_length exceeds maximum",
        "AlgorandUsdcVault",
    )
    expect_fail(
        lambda: deploy_app(
            client,
            deployer_sk,
            "AlgorandUsdcVault",
            VAULT_SCHEMA_INTS,
            SCHEMA_BYTES,
            abi_args(
                VAULT_CREATE,
                [usdc, algo_gh, b"\x11" * 32, pauser_addr, PER_TX_CAP, EPOCH_CAP, EPOCH_LENGTH, 2_000_000, TRANSFER_TTL, ZERO_ADDRESS],
            ),
        ),
        "timelock exceeds maximum",
        "AlgorandUsdcVault",
    )
    _ = deployer_addr


def test_mb13_readonly_config_getters(env):
    client = env["client"]
    vault = env["vault"]
    for method, expected in (
        ("get_epoch_cap()uint64", EPOCH_CAP),
        ("get_wallet_hourly_cap()uint64", WALLET_HOURLY_CAP),
        ("get_epoch_length()uint64", EPOCH_LENGTH),
        ("get_threshold()uint64", THRESHOLD),
        ("get_guardian_count()uint64", 3),
        ("get_bootstrapped()uint64", 1),
        ("get_rotation_nonce()uint64", 0),
        ("get_guardian_epoch()uint64", 0),
        ("get_fee_bps()uint64", 25),
        ("get_min_fee()uint64", 100_000),
        ("get_ops_reserve_cap()uint64", 0),
        ("get_ops_reserve_balance()uint64", 0),
        ("get_voi_liquidity_surplus()uint64", 0),
    ):
        result = call_app(client, env["user_sk"], vault, method, [])
        assert decode_uint64_return(result) == expected


def test_receiver_not_opted_in_mint_fails(env):
    amount = 190_000
    minted = net_of(amount)
    lock = lock_usdc(env, amount)
    nonce = decode_uint64_return(lock)
    stranger, stranger_sk = new_account(env["voi_client"], env["voi_dispenser_sk"])
    expect_fail(lambda: mint_locked(env, nonce, minted, recipient=stranger))
    _ = stranger_sk
    mint_locked(env, nonce, minted)


def test_f03_leaky_bucket_boundary_burst_rejected(env):
    """A full epoch_cap spend cannot be repeated after only a partial wait."""
    burst_addr, burst_sk = other_user(env)
    over_addr, over_sk = other_user(env)
    ok_addr, ok_sk = other_user(env)
    extra_addr, extra_sk = other_user(env)
    freeze_time([env["client"], env["voi_client"]])
    fill_bucket(env)
    last_ts = env["voi"].global_uint("epoch_start")
    unfreeze_time([env["client"], env["voi_client"]])

    advance_time([env["client"], env["voi_client"]], env["user_sk"], 600)
    freeze_time([env["client"], env["voi_client"]])
    elapsed_now = latest_timestamp(env["voi_client"]) - last_ts
    assert 0 < elapsed_now < EPOCH_LENGTH
    # A partial hour cannot refill a full per-transaction spend.
    assert leaky_refilled(elapsed_now + 5, EPOCH_CAP, EPOCH_LENGTH) < PER_TX_CAP

    burst = lock_usdc(env, PER_TX_CAP, recipient=burst_addr, user_sk=burst_sk)
    burst_nonce = decode_uint64_return(burst)
    expect_fail(
        lambda: mint_locked(env, burst_nonce, net_of(PER_TX_CAP), recipient=burst_addr),
        "epoch rate limit",
    )
    assert env["voi"].global_uint("epoch_outflow") == EPOCH_CAP
    assert env["voi"].global_uint("epoch_start") == last_ts

    # Only the linearly refilled amount is spendable.
    elapsed = latest_timestamp(env["voi_client"]) - last_ts
    assert 0 < elapsed < EPOCH_LENGTH
    allowed = leaky_refilled(elapsed, EPOCH_CAP, EPOCH_LENGTH)
    assert 0 < allowed < EPOCH_CAP

    over = lock_usdc(env, gross_for_net(allowed + 1), recipient=over_addr, user_sk=over_sk)
    over_nonce = decode_uint64_return(over)
    expect_fail(
        lambda: mint_locked(env, over_nonce, allowed + 1, recipient=over_addr),
        "epoch rate limit",
    )

    permitted = lock_usdc(env, gross_for_net(allowed), recipient=ok_addr, user_sk=ok_sk)
    permitted_nonce = decode_uint64_return(permitted)
    mint_locked(env, permitted_nonce, allowed, recipient=ok_addr)
    assert env["voi"].global_uint("epoch_outflow") <= EPOCH_CAP

    remaining = leaky_available(env, latest_timestamp(env["voi_client"]))
    blocked = remaining + 1
    extra = lock_usdc(env, gross_for_net(blocked), recipient=extra_addr, user_sk=extra_sk)
    extra_nonce = decode_uint64_return(extra)
    expect_fail(
        lambda: mint_locked(env, extra_nonce, blocked, recipient=extra_addr),
        "epoch rate limit",
    )
    unfreeze_time([env["client"], env["voi_client"]])


def test_f03_leaky_bucket_full_refill_after_epoch_length(env):
    other_addr, other_sk = other_user(env)
    freeze_time([env["client"], env["voi_client"]])
    fill_bucket(env)
    last_ts = env["voi"].global_uint("epoch_start")
    unfreeze_time([env["client"], env["voi_client"]])

    advance_time([env["client"], env["voi_client"]], env["user_sk"], EPOCH_LENGTH)
    elapsed = latest_timestamp(env["voi_client"]) - last_ts
    assert elapsed >= EPOCH_LENGTH
    # After a full epoch_length wait the bucket is empty, so epoch_cap can be spent again.
    freeze_time([env["client"], env["voi_client"]])
    fill_bucket(env)
    assert env["voi"].global_uint("epoch_outflow") == EPOCH_CAP

    extra = lock_usdc(env, gross_for_net(1), recipient=other_addr, user_sk=other_sk)
    extra_nonce = decode_uint64_return(extra)
    expect_fail(lambda: mint_locked(env, extra_nonce, 1, recipient=other_addr), "epoch rate limit")
    unfreeze_time([env["client"], env["voi_client"]])


def test_f03_leaky_bucket_wide_math_does_not_overflow_uint64(
    client, voi_client, dispenser, voi_dispenser
):
    wide_epoch_cap = 10**18
    elapsed_target = 20
    assert elapsed_target * wide_epoch_cap > 2**64 - 1
    env = _deploy_env(
        client,
        voi_client,
        dispenser,
        voi_dispenser,
        per_tx_cap=PER_TX_CAP,
        epoch_cap=wide_epoch_cap,
        epoch_length=EPOCH_LENGTH,
    )
    amount = 150_000
    minted = net_of(amount)
    lock_and_mint(env, amount)
    last_ts = env["voi"].global_uint("epoch_start")
    assert env["voi"].global_uint("epoch_outflow") == minted

    advance_time([env["client"], env["voi_client"]], env["user_sk"], elapsed_target)
    now = latest_timestamp(env["voi_client"])
    elapsed = now - last_ts
    assert 0 < elapsed < EPOCH_LENGTH
    assert elapsed * wide_epoch_cap > 2**64 - 1

    # A naive uint64 multiply would panic here; wide mulw/divmodw must refill cleanly.
    lock_and_mint(env, amount)
    used = env["voi"].global_uint("epoch_outflow")
    refilled = leaky_refilled(elapsed + 1, wide_epoch_cap, EPOCH_LENGTH)
    # elapsed+1 is a lower bound on the mint round; refill dwarfs the small used amount.
    assert refilled >= minted
    assert used == minted


def _flag_wallet(env, app, client, genesis, wallet: str, reason: bytes = b"hourly cap"):
    extra = flag_wallet_extra(
        admin_nonce=app.global_uint("admin_nonce"), wallet=wallet, reason=reason
    )
    idx, sigs = sign_admin(
        env["guardians"],
        action=MSG_FLAG_WALLET,
        genesis=genesis,
        app_id=app.app_id,
        extra=extra,
        guardian_epoch=app.global_uint("guardian_epoch"),
    )
    return call_app(
        client,
        env["user_sk"],
        app,
        "flag_wallet(pay,address,byte[],byte[],byte[])void",
        [0, wallet, reason, idx, sigs],
        boxes=[b"G", flag_box(wallet)],
        accounts=[wallet],
        extra_txns=[payment(client, env["user_sk"], app.address, FLAG_BOX_MBR)],
    )


def _unflag_wallet(env, app, client, genesis, wallet: str):
    extra = unflag_wallet_extra(admin_nonce=app.global_uint("admin_nonce"), wallet=wallet)
    idx, sigs = sign_admin(
        env["guardians"],
        action=MSG_UNFLAG_WALLET,
        genesis=genesis,
        app_id=app.app_id,
        extra=extra,
        guardian_epoch=app.global_uint("guardian_epoch"),
    )
    return call_app(
        client,
        env["user_sk"],
        app,
        "unflag_wallet(address,byte[],byte[])void",
        [wallet, idx, sigs],
        boxes=[b"G", flag_box(wallet)],
        accounts=[wallet],
    )


def test_hourly_cap_single_and_cumulative_and_refill(env):
    expect_fail(lambda: lock_usdc(env, PER_TX_CAP + 1), "per-transaction cap")
    other_addr, other_sk = other_user(env)
    freeze_time([env["client"], env["voi_client"]])
    lock_and_mint(env, 6_000_000)
    expect_fail(lambda: lock_usdc(env, 4_000_001), "wallet hourly")
    lock_and_mint(env, 4_000_000)
    expect_fail(lambda: lock_usdc(env, 200_000), "wallet hourly")
    remaining_mint = EPOCH_CAP - env["voi"].global_uint("epoch_outflow")
    other_lock = lock_usdc(
        env, gross_for_net(remaining_mint + 1), recipient=other_addr, user_sk=other_sk
    )
    other_nonce = decode_uint64_return(other_lock)
    expect_fail(
        lambda: mint_locked(env, other_nonce, remaining_mint + 1, recipient=other_addr),
        "epoch rate limit",
    )
    minted_before_refill = env["voi"].global_uint("total_minted")
    unfreeze_time([env["client"], env["voi_client"]])
    advance_time([env["client"], env["voi_client"]], env["user_sk"], EPOCH_LENGTH)
    lock_and_mint(env, PER_TX_CAP)
    assert env["voi"].global_uint("total_minted") == minted_before_refill + net_of(PER_TX_CAP)


def test_on_chain_flag_blocks_and_unflag_restores(env):
    client = env["client"]
    voi_client = env["voi_client"]
    flagged = call_app(
        client,
        env["user_sk"],
        env["vault"],
        "is_wallet_flagged(address)bool",
        [env["user_addr"]],
        boxes=[flag_box(env["user_addr"])],
        accounts=[env["user_addr"]],
    )
    assert decode_bool_return(flagged) is False

    _flag_wallet(env, env["vault"], client, env["algo_gh"], env["user_addr"], b"attempted > $10")
    flagged = call_app(
        client,
        env["user_sk"],
        env["vault"],
        "is_wallet_flagged(address)bool",
        [env["user_addr"]],
        boxes=[flag_box(env["user_addr"])],
        accounts=[env["user_addr"]],
    )
    assert decode_bool_return(flagged) is True
    expect_fail(lambda: lock_usdc(env, 200_000), "wallet is flagged")

    _unflag_wallet(env, env["vault"], client, env["algo_gh"], env["user_addr"])
    nonce = decode_uint64_return(lock_usdc(env, 250_000))
    mint_locked(env, nonce, net_of(250_000))

    _flag_wallet(env, env["voi"], voi_client, env["voi_gh"], env["user_addr"], b"attempted > $10")
    expect_fail(lambda: burn_bridged(env, 150_000), "wallet is flagged")
    _unflag_wallet(env, env["voi"], voi_client, env["voi_gh"], env["user_addr"])
    burn_nonce = decode_uint64_return(burn_bridged(env, 150_000))
    release_burned(env, burn_nonce, net_of(150_000))

    # Replay of the flag approval must fail because admin_nonce advanced.
    extra = flag_wallet_extra(admin_nonce=0, wallet=env["user_addr"], reason=b"attempted > $10")
    idx, sigs = sign_admin(
        env["guardians"],
        action=MSG_FLAG_WALLET,
        genesis=env["algo_gh"],
        app_id=env["vault"].app_id,
        extra=extra,
        guardian_epoch=env["vault"].global_uint("guardian_epoch"),
    )
    expect_fail(
        lambda: call_app(
            client,
            env["user_sk"],
            env["vault"],
            "flag_wallet(pay,address,byte[],byte[],byte[])void",
            [0, env["user_addr"], b"attempted > $10", idx, sigs],
            boxes=[b"G", flag_box(env["user_addr"])],
            accounts=[env["user_addr"]],
            extra_txns=[payment(client, env["user_sk"], env["vault"].address, FLAG_BOX_MBR)],
        ),
        "invalid guardian signature",
        "AlgorandUsdcVault",
    )
