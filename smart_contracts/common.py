"""Shared AVM helpers for the USDC bridge contracts.

Canonical transfer encoding is fixed-width. The nullifier is the SHA-512/256
digest of that encoding, so a claim cannot be replayed by changing unsigned
bytes (the failure mode of the November 2026 Aramid bridge exploit).
"""

from algopy import (
    Account,
    Bytes,
    Global,
    TransactionType,
    Txn,
    UInt64,
    gtxn,
    op,
    subroutine,
    urange,
)

PROTOCOL_TAG = b"VOIUSDCBR1"
PROTOCOL_VERSION = 1
USDC_DECIMALS = 6
MAX_GUARDIANS = 7
MIN_GUARDIANS = 3
GUARDIAN_BOX = b"G"
PENDING_BOX = b"P"
NULLIFIER_PREFIX = b"C"
NONCE_PREFIX = b"N"
TRANSFER_PREFIX = b"T"
WALLET_BUCKET_PREFIX = b"W"
FLAG_PREFIX = b"F"
CONSUMED_FLAG = b"\x01"

MSG_TRANSFER = 1
MSG_UNPAUSE = 2
MSG_ROTATE = 3
MSG_CANCEL_ROTATE = 4
MSG_GUARDIAN_PROPOSE_UNPAUSE = 5
MSG_SET_PAUSER = 6
MSG_REFUND = 7
MSG_ACCEPT_GUARDIANS = 8
MSG_SET_RECOVERY = 9
MSG_FLAG_WALLET = 10
MSG_UNFLAG_WALLET = 11
MSG_CLEANUP_TRANSFER = 12
MSG_SET_FEE_CONFIG = 13
MSG_WITHDRAW_OPS_RESERVE = 14

# ~38 days at 3.3s/round. Bounds Global.round + timelock additions.
MAX_TIMELOCK_ROUNDS = 1_000_000
# Rotation proposals must expire within this many rounds of submission.
# 30_000 rounds is about a day at 2.8s/round, matching the production timelock.
MAX_PROPOSAL_LIFETIME_ROUNDS = 30_000
# epoch_length is a timestamp window in seconds. 1_000_000s is about 11.5 days.
MAX_EPOCH_LENGTH = 1_000_000
# Production caps: $10.00 USDC at 6 decimals, refilled over one hour.
HOURLY_CAP = 10_000_000
HOUR_SECONDS = 3_600
MAX_FLAG_REASON = 64

# Bridge fee: 0.25% with a $0.10 floor. Protocol ceilings cannot be raised
# even by a guardian quorum.
DEFAULT_FEE_BPS = 25
DEFAULT_MIN_FEE = 100_000
MAX_FEE_BPS = 100
MAX_MIN_FEE = 1_000_000
FEE_DENOMINATOR = 10_000

# Seconds a transfer may be claimed on the destination before it is refund-only.
MIN_TRANSFER_TTL = 3_600
MAX_TRANSFER_TTL = 30 * 24 * 3_600

# A recovery rotation waits this many ordinary timelocks, so a live guardian
# quorum always has time to cancel it.
RECOVERY_DELAY_MULTIPLIER = 7

# Box MBR = 2_500 + 400 * (name_len + value_len)
NULLIFIER_BOX_MBR = 2_500 + 400 * (1 + 32 + 1)
NONCE_BOX_MBR = 2_500 + 400 * (1 + 8 + 8 + 1)
CLAIM_BOX_MBR = NULLIFIER_BOX_MBR + NONCE_BOX_MBR
# Outbound transfer record: sender(32) || recipient(32) || amount(8) || deadline(8)
TRANSFER_RECORD_LENGTH = 80
TRANSFER_BOX_MBR = 2_500 + 400 * (1 + 8 + TRANSFER_RECORD_LENGTH)
# Per-wallet leaky bucket: last_ts(8) || used(8)
WALLET_BUCKET_VALUE_LEN = 16
WALLET_BUCKET_BOX_MBR = 2_500 + 400 * (1 + 32 + WALLET_BUCKET_VALUE_LEN)
# Flag record: timestamp(8) || reason
FLAG_BOX_MBR = 2_500 + 400 * (1 + 32 + 8 + MAX_FLAG_REASON)
LOCK_BOX_MBR = TRANSFER_BOX_MBR + WALLET_BUCKET_BOX_MBR
CLAIM_WITH_WALLET_MBR = CLAIM_BOX_MBR + WALLET_BUCKET_BOX_MBR
BOX_BASE_MBR = 2_500
BOX_BYTE_MBR = 400


@subroutine
def assert_safe_payment(txn: gtxn.PaymentTransaction) -> None:
    assert txn.type == TransactionType.Payment, "expected payment"
    assert txn.rekey_to == Global.zero_address, "rekey_to must be zero"
    assert txn.close_remainder_to == Global.zero_address, "close_remainder_to must be zero"


@subroutine
def assert_safe_asset_transfer(txn: gtxn.AssetTransferTransaction) -> None:
    assert txn.type == TransactionType.AssetTransfer, "expected asset transfer"
    assert txn.rekey_to == Global.zero_address, "rekey_to must be zero"
    assert txn.asset_close_to == Global.zero_address, "asset_close_to must be zero"
    assert txn.asset_sender == Global.zero_address, "asset_sender must be zero"


@subroutine
def assert_safe_app_call() -> None:
    assert Txn.rekey_to == Global.zero_address, "rekey_to must be zero"
    assert Txn.close_remainder_to == Global.zero_address, "close_remainder_to must be zero"
    assert Txn.asset_close_to == Global.zero_address, "asset_close_to must be zero"


@subroutine
def assert_local_genesis(expected: Bytes) -> None:
    assert Global.genesis_hash == expected, "wrong local genesis hash"


@subroutine
def assert_create_params(
    local_genesis: Bytes,
    peer_genesis: Bytes,
    epoch_length: UInt64,
    timelock_rounds: UInt64,
    transfer_ttl: UInt64,
) -> None:
    assert local_genesis.length == 32, "local genesis must be 32 bytes"
    assert peer_genesis.length == 32, "peer genesis must be 32 bytes"
    assert local_genesis != peer_genesis, "local and peer genesis must differ"
    assert_local_genesis(local_genesis)
    assert epoch_length > 0, "epoch_length required"
    assert epoch_length <= MAX_EPOCH_LENGTH, "epoch_length exceeds maximum"
    assert timelock_rounds > 0, "timelock required"
    assert timelock_rounds <= MAX_TIMELOCK_ROUNDS, "timelock exceeds maximum"
    assert transfer_ttl >= MIN_TRANSFER_TTL, "transfer_ttl below minimum"
    assert transfer_ttl <= MAX_TRANSFER_TTL, "transfer_ttl exceeds maximum"


@subroutine
def checked_add(a: UInt64, b: UInt64) -> UInt64:
    result = a + b
    assert result >= a, "uint64 overflow"
    return result


@subroutine
def checked_sub(a: UInt64, b: UInt64) -> UInt64:
    assert a >= b, "uint64 underflow"
    return a - b


@subroutine
def box_mbr(name_len: UInt64, value_len: UInt64) -> UInt64:
    return BOX_BASE_MBR + BOX_BYTE_MBR * (name_len + value_len)


@subroutine
def encode_transfer(
    src_chain: Bytes,
    dst_chain: Bytes,
    src_app: UInt64,
    dst_app: UInt64,
    nonce: UInt64,
    asset_id: UInt64,
    recipient: Account,
    amount: UInt64,
    deadline: UInt64,
    guardian_epoch: UInt64,
) -> Bytes:
    """Fixed-width canonical transfer payload. No variable-length fields."""
    assert src_chain.length == 32, "src_chain must be 32 bytes"
    assert dst_chain.length == 32, "dst_chain must be 32 bytes"
    return (
        Bytes(PROTOCOL_TAG)
        + Bytes(b"\x01")
        + op.itob(UInt64(MSG_TRANSFER))
        + op.itob(guardian_epoch)
        + src_chain
        + dst_chain
        + op.itob(src_app)
        + op.itob(dst_app)
        + op.itob(nonce)
        + op.itob(asset_id)
        + recipient.bytes
        + op.itob(amount)
        + op.itob(deadline)
    )


@subroutine
def transfer_digest(
    src_chain: Bytes,
    dst_chain: Bytes,
    src_app: UInt64,
    dst_app: UInt64,
    nonce: UInt64,
    asset_id: UInt64,
    recipient: Account,
    amount: UInt64,
    deadline: UInt64,
    guardian_epoch: UInt64,
) -> Bytes:
    return op.sha512_256(
        encode_transfer(
            src_chain,
            dst_chain,
            src_app,
            dst_app,
            nonce,
            asset_id,
            recipient,
            amount,
            deadline,
            guardian_epoch,
        )
    )


@subroutine
def admin_digest(action: UInt64, guardian_epoch: UInt64, extra: Bytes) -> Bytes:
    return op.sha512_256(
        Bytes(PROTOCOL_TAG)
        + Bytes(b"\x01")
        + op.itob(action)
        + Global.genesis_hash
        + op.itob(Global.current_application_id.id)
        + op.itob(guardian_epoch)
        + extra
    )


@subroutine
def nullifier_key(digest: Bytes) -> Bytes:
    return Bytes(NULLIFIER_PREFIX) + digest


@subroutine
def nonce_key(src_app: UInt64, nonce: UInt64) -> Bytes:
    return Bytes(NONCE_PREFIX) + op.itob(src_app) + op.itob(nonce)


@subroutine
def transfer_key(nonce: UInt64) -> Bytes:
    return Bytes(TRANSFER_PREFIX) + op.itob(nonce)


@subroutine
def wallet_bucket_key(wallet: Account) -> Bytes:
    return Bytes(WALLET_BUCKET_PREFIX) + wallet.bytes


@subroutine
def flag_key(wallet: Account) -> Bytes:
    return Bytes(FLAG_PREFIX) + wallet.bytes


@subroutine
def assert_wallet_not_flagged(wallet: Account) -> None:
    assert wallet != Global.zero_address, "zero wallet"
    assert not box_exists(flag_key(wallet)), "wallet is flagged"


@subroutine
def record_transfer(
    nonce: UInt64,
    sender: Account,
    recipient: Account,
    amount: UInt64,
    transfer_ttl: UInt64,
) -> UInt64:
    """Store an outbound transfer and return its deadline.

    The deadline is fixed here and signed by guardians, so the destination
    cannot honor the transfer after it. That is what makes a later refund safe.
    """
    deadline = Global.latest_timestamp + transfer_ttl
    op.Box.put(
        transfer_key(nonce),
        sender.bytes + recipient.bytes + op.itob(amount) + op.itob(deadline),
    )
    return deadline


@subroutine
def take_refund(nonce: UInt64) -> tuple[Bytes, Account, UInt64]:
    """Delete an expired transfer record and return (record, sender, amount)."""
    key = transfer_key(nonce)
    record, exists = op.Box.get(key)
    assert exists, "no refundable transfer"
    assert Global.latest_timestamp > op.extract_uint64(record, 72), "transfer deadline not passed"
    assert op.Box.delete(key), "transfer box delete failed"
    return record, Account(op.extract(record, 0, 32)), op.extract_uint64(record, 64)


@subroutine
def take_claimed_transfer(nonce: UInt64) -> tuple[Bytes, Account]:
    """Delete a claimed transfer record and return (record, sender).

    Guardians must attest that the destination nonce was consumed. This
    contract cannot see the other chain, so the quorum signature is the proof.
    """
    key = transfer_key(nonce)
    record, exists = op.Box.get(key)
    assert exists, "no claimed transfer"
    assert op.Box.delete(key), "transfer box delete failed"
    return record, Account(op.extract(record, 0, 32))


@subroutine
def refund_recipient(sender: Account, refund_to: Account) -> Account:
    """Pay the original sender unless guardians attested a fallback address."""
    if refund_to == Global.zero_address or refund_to == sender:
        return sender
    return refund_to


@subroutine
def box_exists(key: Bytes) -> bool:
    _value, exists = op.Box.get(key)
    return exists


@subroutine
def guardian_pubkey(index: UInt64) -> Bytes:
    return op.Box.extract(Bytes(GUARDIAN_BOX), index * 32, 32)


@subroutine
def validate_guardian_set(keys: Bytes, threshold: UInt64) -> UInt64:
    assert keys.length % 32 == 0, "guardian keys must be 32-byte aligned"
    count = keys.length // 32
    assert count >= MIN_GUARDIANS, "need at least 3 guardians"
    assert count <= MAX_GUARDIANS, "too many guardians"
    assert threshold > count // 2, "threshold must be a strict majority"
    assert threshold <= count, "threshold exceeds guardian count"
    zero = Bytes(b"\x00" * 32)
    for i in urange(MAX_GUARDIANS):
        if i < count:
            key_i = op.extract(keys, i * 32, 32)
            assert key_i != zero, "guardian key cannot be zero"
            for j in urange(MAX_GUARDIANS):
                if j < i:
                    assert key_i != op.extract(keys, j * 32, 32), "duplicate guardian key"
    return count


@subroutine
def verify_m_of_n(
    digest: Bytes,
    indices: Bytes,
    signatures: Bytes,
    guardian_count: UInt64,
    required: UInt64,
) -> None:
    """Verify M-of-N Ed25519 signatures with strictly ascending guardian indices."""
    assert guardian_count >= MIN_GUARDIANS, "guardians not initialized"
    assert required > 0, "threshold must be non-zero"
    n = indices.length
    assert n >= required, "below threshold"
    assert n <= guardian_count, "too many signatures"
    assert signatures.length == n * 64, "signature length mismatch"
    prev = UInt64(0)
    for i in urange(MAX_GUARDIANS):
        if i < n:
            idx = op.getbyte(indices, i)
            assert idx < guardian_count, "guardian index out of range"
            if i > 0:
                assert idx > prev, "guardian indices must be strictly ascending"
            prev = idx
            pubkey = guardian_pubkey(idx)
            sig = op.extract(signatures, i * 64, 64)
            assert op.ed25519verify_bare(digest, sig, pubkey), "invalid guardian signature"


@subroutine
def consume_claim(digest: Bytes, src_app: UInt64, nonce: UInt64) -> None:
    """Create permanent nullifier boxes. Must run before any asset movement."""
    nkey = nullifier_key(digest)
    okey = nonce_key(src_app, nonce)
    assert not box_exists(nkey), "claim already consumed"
    assert not box_exists(okey), "nonce already consumed"
    assert op.Box.create(nkey, 1), "nullifier box create failed"
    assert op.Box.create(okey, 1), "nonce box create failed"
    op.Box.put(nkey, Bytes(CONSUMED_FLAG))
    op.Box.put(okey, Bytes(CONSUMED_FLAG))


@subroutine
def refill_bucket(
    epoch_cap: UInt64,
    epoch_length: UInt64,
    last_ts: UInt64,
    current_used: UInt64,
) -> tuple[UInt64, UInt64]:
    """Linear leaky-bucket refill using `Global.latest_timestamp`.

    Refill is `floor(elapsed * epoch_cap / epoch_length)` computed with 128-bit
    `mulw`/`divmodw` so a large `epoch_cap` cannot overflow uint64. Rounding
    never grants extra capacity: leftover fractional refill is discarded when
    `last_ts` advances, and `last_ts` is left unchanged when the floored refill
    is still zero.
    """
    assert epoch_length > 0, "epoch_length required"
    now = Global.latest_timestamp
    if current_used == 0:
        return now, UInt64(0)

    assert now >= last_ts, "timestamp moved backwards"
    elapsed = now - last_ts
    if elapsed >= epoch_length:
        return now, UInt64(0)

    if elapsed > 0:
        high, low = op.mulw(elapsed, epoch_cap)
        quot_high, quot_low, _rem_high, _rem_low = op.divmodw(
            high, low, UInt64(0), epoch_length
        )
        assert quot_high == 0, "refill quotient overflow"
        refilled = quot_low
        if refilled >= current_used:
            return now, UInt64(0)
        if refilled > 0:
            return now, current_used - refilled
        # refilled == 0: keep last_ts so rapid small waits still accumulate.
    return last_ts, current_used


@subroutine
def apply_rate_limit(
    amount: UInt64,
    per_tx_cap: UInt64,
    epoch_cap: UInt64,
    epoch_length: UInt64,
    epoch_start: UInt64,
    epoch_outflow: UInt64,
) -> tuple[UInt64, UInt64]:
    """Rolling leaky bucket with linear refill over `epoch_length` seconds.

    Reuses the existing `epoch_start` / `epoch_outflow` slots as last accounted
    timestamp and used capacity.
    """
    assert amount > 0, "amount must be non-zero"
    assert amount <= per_tx_cap, "per-transaction cap exceeded"
    last_ts, current_used = refill_bucket(epoch_cap, epoch_length, epoch_start, epoch_outflow)
    new_used = checked_add(current_used, amount)
    assert new_used <= epoch_cap, "epoch rate limit exceeded"
    return last_ts, new_used


@subroutine
def apply_wallet_rate_limit(
    wallet: Account,
    amount: UInt64,
    wallet_hourly_cap: UInt64,
    epoch_length: UInt64,
) -> None:
    """Enforce the per-wallet hourly leaky bucket stored in box `W || wallet`."""
    assert amount > 0, "amount must be non-zero"
    assert amount <= wallet_hourly_cap, "wallet hourly cap exceeded"
    key = wallet_bucket_key(wallet)
    value, exists = op.Box.get(key)
    last_ts = UInt64(0)
    current_used = UInt64(0)
    if exists:
        assert value.length == WALLET_BUCKET_VALUE_LEN, "wallet bucket length"
        last_ts = op.extract_uint64(value, 0)
        current_used = op.extract_uint64(value, 8)
    else:
        assert op.Box.create(key, WALLET_BUCKET_VALUE_LEN), "wallet bucket create failed"
    last_ts, current_used = refill_bucket(
        wallet_hourly_cap, epoch_length, last_ts, current_used
    )
    new_used = checked_add(current_used, amount)
    assert new_used <= wallet_hourly_cap, "wallet hourly rate limit exceeded"
    op.Box.put(key, op.itob(last_ts) + op.itob(new_used))


@subroutine
def write_wallet_flag(wallet: Account, reason: Bytes) -> None:
    assert wallet != Global.zero_address, "zero wallet"
    assert reason.length > 0, "flag reason required"
    assert reason.length <= MAX_FLAG_REASON, "flag reason too long"
    key = flag_key(wallet)
    value = op.itob(Global.latest_timestamp) + reason
    if box_exists(key):
        assert op.Box.delete(key), "flag box delete failed"
    assert op.Box.create(key, value.length), "flag box create failed"
    op.Box.put(key, value)


@subroutine
def clear_wallet_flag(wallet: Account) -> None:
    assert wallet != Global.zero_address, "zero wallet"
    assert op.Box.delete(flag_key(wallet)), "wallet is not flagged"


@subroutine
def wallet_flag_record(wallet: Account) -> tuple[bool, UInt64, Bytes]:
    value, exists = op.Box.get(flag_key(wallet))
    if not exists:
        return False, UInt64(0), Bytes(b"")
    assert value.length >= 8, "flag record length"
    return True, op.extract_uint64(value, 0), op.extract(value, 8, value.length - 8)


@subroutine
def ceil_two_thirds(count: UInt64) -> UInt64:
    return (count * 2 + 2) // 3


@subroutine
def compute_bridge_fee(gross_amount: UInt64, fee_bps: UInt64, min_fee: UInt64) -> UInt64:
    """Return `max(ceil(gross * fee_bps / 10_000), min_fee)`.

    The percentage uses 128-bit `mulw`/`divmodw` so `gross * fee_bps` cannot
    overflow uint64. Ceiling never undercharges a fractional micro-unit.
    """
    assert fee_bps <= MAX_FEE_BPS, "fee_bps exceeds protocol ceiling"
    assert min_fee <= MAX_MIN_FEE, "min_fee exceeds protocol ceiling"
    high, low = op.mulw(gross_amount, fee_bps)
    bumped_low = low + (FEE_DENOMINATOR - 1)
    bumped_high = high
    if bumped_low < low:
        bumped_high = checked_add(high, UInt64(1))
    quot_high, quot_low, _rem_high, _rem_low = op.divmodw(
        bumped_high, bumped_low, UInt64(0), UInt64(FEE_DENOMINATOR)
    )
    assert quot_high == 0, "fee quotient overflow"
    fee = quot_low
    if min_fee > fee:
        fee = min_fee
    assert gross_amount > fee, "amount must exceed bridge fee"
    return fee


@subroutine
def accrue_bridge_fee(
    fee: UInt64,
    ops_reserve_balance: UInt64,
    ops_reserve_cap: UInt64,
    voi_liquidity_surplus: UInt64,
) -> tuple[UInt64, UInt64]:
    """Credit `fee` to the ops reserve up to the cap; overflow goes to Voi surplus."""
    room = UInt64(0)
    if ops_reserve_balance < ops_reserve_cap:
        room = ops_reserve_cap - ops_reserve_balance
    to_ops = fee
    if fee > room:
        to_ops = room
    to_surplus = fee - to_ops
    return (
        checked_add(ops_reserve_balance, to_ops),
        checked_add(voi_liquidity_surplus, to_surplus),
    )


@subroutine
def vault_required_backing(
    total_locked: UInt64,
    ops_reserve_balance: UInt64,
    voi_liquidity_surplus: UInt64,
) -> UInt64:
    """User principal plus segregated fee balances. Fees never back circulating bUSDC."""
    return checked_add(checked_add(total_locked, ops_reserve_balance), voi_liquidity_surplus)


@subroutine
def apply_ops_reserve_cap(
    ops_reserve_balance: UInt64,
    ops_reserve_cap: UInt64,
    voi_liquidity_surplus: UInt64,
) -> tuple[UInt64, UInt64]:
    """If the cap is lowered below the current reserve, overflow becomes surplus."""
    if ops_reserve_balance <= ops_reserve_cap:
        return ops_reserve_balance, voi_liquidity_surplus
    overflow = ops_reserve_balance - ops_reserve_cap
    return ops_reserve_cap, checked_add(voi_liquidity_surplus, overflow)
