"""Bridge fee, operating reserve, and Voi liquidity surplus tests."""

from __future__ import annotations

from algosdk import encoding
from algosdk.constants import ZERO_ADDRESS

from bridge_lib.attestation import MSG_SET_FEE_CONFIG, MSG_WITHDRAW_OPS_RESERVE
from tests.support import (
    advance_time,
    asset_balance,
    bridge_fee,
    call_app,
    decode_uint64_return,
    flag_box,
    net_of,
    new_account,
    opt_in,
    sign_admin,
    transfer_amount,
)
from tests.test_bridge import (
    TRANSFER_TTL,
    burn_bridged,
    env,  # noqa: F401
    expect_fail,
    lock_usdc,
    mint_locked,
    other_user,
    release_burned,
)
from tests.test_operations import expire, lock

SET_FEE_CONFIG = (
    "set_fee_config(uint64,uint64,uint64,address,address,byte[],byte[])void"
)
WITHDRAW_OPS = "withdraw_ops_reserve(uint64,byte[],byte[])void"
SWEEP = "sweep_voi_liquidity()void"
MAX_FEE_BPS = 100
MAX_MIN_FEE = 1_000_000
PAST_DEADLINE = TRANSFER_TTL + 1_000


def _u64(value: int) -> bytes:
    return value.to_bytes(8, "big")


def _set_fee_config(
    env,
    *,
    side: str = "vault",
    fee_bps: int = 25,
    min_fee: int = 100_000,
    ops_reserve_cap: int = 0,
    ops_treasury: str = ZERO_ADDRESS,
    voi_liquidity_treasury: str = ZERO_ADDRESS,
):
    app = env[side]
    client = env["client"] if side == "vault" else env["voi_client"]
    genesis = env["algo_gh"] if side == "vault" else env["voi_gh"]
    extra = (
        _u64(app.global_uint("admin_nonce"))
        + _u64(fee_bps)
        + _u64(min_fee)
        + _u64(ops_reserve_cap)
        + encoding.decode_address(ops_treasury)
        + encoding.decode_address(voi_liquidity_treasury)
    )
    idx, sigs = sign_admin(
        env["guardians"],
        action=MSG_SET_FEE_CONFIG,
        genesis=genesis,
        app_id=app.app_id,
        extra=extra,
        guardian_epoch=app.global_uint("guardian_epoch"),
    )
    accounts = [addr for addr in (ops_treasury, voi_liquidity_treasury) if addr != ZERO_ADDRESS]
    return call_app(
        client,
        env["user_sk"],
        app,
        SET_FEE_CONFIG,
        [fee_bps, min_fee, ops_reserve_cap, ops_treasury, voi_liquidity_treasury, idx, sigs],
        boxes=[b"G"],
        accounts=accounts or None,
    )


def _withdraw_ops(env, amount: int, *, side: str = "vault", treasury: str):
    app = env[side]
    client = env["client"] if side == "vault" else env["voi_client"]
    genesis = env["algo_gh"] if side == "vault" else env["voi_gh"]
    asset = env["usdc"] if side == "vault" else env["bridged"]
    extra = _u64(app.global_uint("admin_nonce")) + _u64(amount)
    idx, sigs = sign_admin(
        env["guardians"],
        action=MSG_WITHDRAW_OPS_RESERVE,
        genesis=genesis,
        app_id=app.app_id,
        extra=extra,
        guardian_epoch=app.global_uint("guardian_epoch"),
    )
    return call_app(
        client,
        env["user_sk"],
        app,
        WITHDRAW_OPS,
        [amount, idx, sigs],
        boxes=[b"G", flag_box(treasury)],
        foreign_assets=[asset],
        accounts=[treasury],
        fee=200_000,
    )


def _sweep(env, *, side: str = "vault", treasury: str, sender_sk: str | None = None):
    app = env[side]
    client = env["client"] if side == "vault" else env["voi_client"]
    asset = env["usdc"] if side == "vault" else env["bridged"]
    return call_app(
        client,
        sender_sk or env["user_sk"],
        app,
        SWEEP,
        [],
        boxes=[flag_box(treasury)],
        foreign_assets=[asset],
        accounts=[treasury],
        fee=200_000,
    )


def _required_backing(app) -> int:
    return (
        app.global_uint("total_locked")
        + app.global_uint("ops_reserve_balance")
        + app.global_uint("voi_liquidity_surplus")
    )


def test_default_min_fee_floor_and_net_principal(env):
    gross = 1_000_000
    fee = bridge_fee(gross)
    assert fee == 100_000
    nonce = decode_uint64_return(lock_usdc(env, gross))
    assert transfer_amount(env["vault"], nonce) == gross - fee
    assert env["vault"].global_uint("total_locked") == gross - fee
    # Default ops_reserve_cap is 0, so the whole fee is Voi liquidity surplus.
    assert env["vault"].global_uint("ops_reserve_balance") == 0
    assert env["vault"].global_uint("voi_liquidity_surplus") == fee
    vault_usdc = asset_balance(env["client"], env["vault"].address, env["usdc"])
    assert vault_usdc >= _required_backing(env["vault"])
    mint_locked(env, nonce, gross - fee)
    assert env["voi"].global_uint("total_minted") == env["vault"].global_uint("total_locked")


def test_percentage_fee_uses_ceil_when_min_fee_is_zero(env):
    _set_fee_config(env, fee_bps=25, min_fee=0, ops_reserve_cap=0)
    gross = 1_000_000
    fee = bridge_fee(gross, fee_bps=25, min_fee=0)
    assert fee == 2_500
    nonce = decode_uint64_return(lock_usdc(env, gross))
    assert transfer_amount(env["vault"], nonce) == gross - fee
    assert env["vault"].global_uint("voi_liquidity_surplus") == fee


def test_rejects_gross_not_above_fee(env):
    expect_fail(lambda: lock_usdc(env, 100_000), "amount must exceed bridge fee")
    expect_fail(lambda: lock_usdc(env, 50_000), "amount must exceed bridge fee")


def test_fee_overflow_into_voi_liquidity_surplus_at_ops_cap(env):
    _set_fee_config(env, ops_reserve_cap=150_000)
    lock_usdc(env, 200_000)
    assert env["vault"].global_uint("ops_reserve_balance") == 100_000
    assert env["vault"].global_uint("voi_liquidity_surplus") == 0
    lock_usdc(env, 200_000)
    assert env["vault"].global_uint("ops_reserve_balance") == 150_000
    assert env["vault"].global_uint("voi_liquidity_surplus") == 50_000
    vault_usdc = asset_balance(env["client"], env["vault"].address, env["usdc"])
    assert vault_usdc >= _required_backing(env["vault"])
    assert env["vault"].global_uint("total_locked") == net_of(200_000) * 2


def test_set_fee_config_enforces_hard_ceilings(env):
    expect_fail(
        lambda: _set_fee_config(env, fee_bps=MAX_FEE_BPS + 1),
        "fee_bps exceeds protocol ceiling",
        "AlgorandUsdcVault",
    )
    expect_fail(
        lambda: _set_fee_config(env, min_fee=MAX_MIN_FEE + 1),
        "min_fee exceeds protocol ceiling",
        "AlgorandUsdcVault",
    )
    _set_fee_config(env, fee_bps=MAX_FEE_BPS, min_fee=MAX_MIN_FEE, ops_reserve_cap=1)
    assert env["vault"].global_uint("fee_bps") == MAX_FEE_BPS
    assert env["vault"].global_uint("min_fee") == MAX_MIN_FEE


def test_withdraw_ops_reserve_and_permissionless_sweep(env):
    ops_addr, ops_sk = new_account(env["client"], env["dispenser_sk"])
    liq_addr, liq_sk = new_account(env["client"], env["dispenser_sk"])
    opt_in(env["client"], ops_sk, env["usdc"])
    opt_in(env["client"], liq_sk, env["usdc"])
    _set_fee_config(
        env,
        ops_reserve_cap=100_000,
        ops_treasury=ops_addr,
        voi_liquidity_treasury=liq_addr,
    )
    lock_usdc(env, 200_000)
    lock_usdc(env, 200_000)
    assert env["vault"].global_uint("ops_reserve_balance") == 100_000
    assert env["vault"].global_uint("voi_liquidity_surplus") == 100_000

    expect_fail(lambda: _withdraw_ops(env, 100_001, treasury=ops_addr), "ops reserve exceeded")
    _withdraw_ops(env, 40_000, treasury=ops_addr)
    assert env["vault"].global_uint("ops_reserve_balance") == 60_000
    assert asset_balance(env["client"], ops_addr, env["usdc"]) == 40_000

    stranger, stranger_sk = new_account(env["client"], env["dispenser_sk"])
    _ = stranger
    _sweep(env, treasury=liq_addr, sender_sk=stranger_sk)
    assert env["vault"].global_uint("voi_liquidity_surplus") == 0
    assert asset_balance(env["client"], liq_addr, env["usdc"]) == 100_000
    vault_usdc = asset_balance(env["client"], env["vault"].address, env["usdc"])
    assert vault_usdc >= _required_backing(env["vault"])
    expect_fail(lambda: _sweep(env, treasury=liq_addr), "no voi liquidity surplus")


def test_refund_returns_principal_and_keeps_fee(env):
    before = asset_balance(env["client"], env["user_addr"], env["usdc"])
    nonce = lock(env)
    expire_clients = [env["client"], env["voi_client"]]
    advance_time(expire_clients, env["user_sk"], PAST_DEADLINE)
    from tests.test_remediations import _submit_refund

    locked = env["vault"].global_uint("total_locked")
    surplus = env["vault"].global_uint("voi_liquidity_surplus")
    _submit_refund(env, nonce)
    assert env["vault"].global_uint("total_locked") == 0
    assert env["vault"].global_uint("voi_liquidity_surplus") == surplus
    assert asset_balance(env["client"], env["user_addr"], env["usdc"]) == before - 300_000 + locked
    vault_usdc = asset_balance(env["client"], env["vault"].address, env["usdc"])
    assert vault_usdc >= _required_backing(env["vault"])


def test_burn_fee_and_voi_sweep(env):
    nonce = decode_uint64_return(lock_usdc(env, 400_000))
    minted = transfer_amount(env["vault"], nonce)
    mint_locked(env, nonce, minted)
    ops_addr, ops_sk = new_account(env["voi_client"], env["voi_dispenser_sk"])
    liq_addr, liq_sk = new_account(env["voi_client"], env["voi_dispenser_sk"])
    opt_in(env["voi_client"], ops_sk, env["bridged"])
    opt_in(env["voi_client"], liq_sk, env["bridged"])
    _set_fee_config(
        env,
        side="voi",
        ops_reserve_cap=50_000,
        ops_treasury=ops_addr,
        voi_liquidity_treasury=liq_addr,
    )
    burn_nonce = decode_uint64_return(burn_bridged(env, minted))
    released = transfer_amount(env["voi"], burn_nonce)
    assert released == net_of(minted)
    assert env["voi"].global_uint("ops_reserve_balance") == 50_000
    assert env["voi"].global_uint("voi_liquidity_surplus") == 50_000
    release_burned(env, burn_nonce, released)
    _withdraw_ops(env, 50_000, side="voi", treasury=ops_addr)
    _sweep(env, side="voi", treasury=liq_addr)
    assert asset_balance(env["voi_client"], ops_addr, env["bridged"]) == 50_000
    assert asset_balance(env["voi_client"], liq_addr, env["bridged"]) == 50_000
    _ = expire
    _ = other_user
