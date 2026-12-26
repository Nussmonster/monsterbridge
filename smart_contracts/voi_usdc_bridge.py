"""Voi bridged-USDC controller: mint on attested Algorand locks, burn to off-ramp."""

from algopy import (
    Account,
    ARC4Contract,
    Asset,
    Box,
    Bytes,
    Global,
    Txn,
    UInt64,
    arc4,
    ensure_budget,
    gtxn,
    itxn,
    log,
    op,
    subroutine,
)

from smart_contracts.common import (
    CLAIM_WITH_WALLET_MBR,
    FLAG_BOX_MBR,
    GUARDIAN_BOX,
    LOCK_BOX_MBR,
    MAX_PROPOSAL_LIFETIME_ROUNDS,
    MSG_ACCEPT_GUARDIANS,
    MSG_CANCEL_ROTATE,
    MSG_CLEANUP_TRANSFER,
    MSG_FLAG_WALLET,
    MSG_GUARDIAN_PROPOSE_UNPAUSE,
    MSG_REFUND,
    MSG_ROTATE,
    MSG_SET_FEE_CONFIG,
    MSG_SET_PAUSER,
    MSG_SET_RECOVERY,
    MSG_UNFLAG_WALLET,
    MSG_UNPAUSE,
    MSG_WITHDRAW_OPS_RESERVE,
    DEFAULT_FEE_BPS,
    DEFAULT_MIN_FEE,
    MAX_FEE_BPS,
    MAX_MIN_FEE,
    PENDING_BOX,
    RECOVERY_DELAY_MULTIPLIER,
    TRANSFER_BOX_MBR,
    USDC_DECIMALS,
    accrue_bridge_fee,
    admin_digest,
    apply_ops_reserve_cap,
    apply_rate_limit,
    apply_wallet_rate_limit,
    assert_create_params,
    assert_local_genesis,
    assert_safe_app_call,
    assert_safe_asset_transfer,
    assert_safe_payment,
    assert_wallet_not_flagged,
    box_mbr,
    ceil_two_thirds,
    checked_add,
    checked_sub,
    clear_wallet_flag,
    compute_bridge_fee,
    consume_claim,
    record_transfer,
    refund_recipient,
    take_claimed_transfer,
    take_refund,
    transfer_digest,
    validate_guardian_set,
    verify_m_of_n,
    wallet_flag_record,
    write_wallet_flag,
)

# 10 billion USDC at 6 decimals. Fits in uint64 and caps bridged supply.
BRIDGED_TOTAL = 10_000_000_000_000_000


class VoiUsdcBridge(ARC4Contract):
    def __init__(self) -> None:
        self.deployer = Global.zero_address
        self.pauser = Global.zero_address
        self.recovery = Global.zero_address
        self.bridged_asset_id = UInt64(0)
        self.peer_app_id = UInt64(0)
        self.peer_usdc_asset_id = UInt64(0)
        self.local_genesis = Bytes(b"")
        self.peer_genesis = Bytes(b"")
        self.threshold = UInt64(0)
        self.guardian_count = UInt64(0)
        self.unpause_threshold = UInt64(0)
        self.total_minted = UInt64(0)
        self.outbound_nonce = UInt64(0)
        self.paused = UInt64(0)
        self.per_tx_cap = UInt64(0)
        self.epoch_cap = UInt64(0)
        self.wallet_hourly_cap = UInt64(0)
        self.epoch_length = UInt64(0)
        self.epoch_start = UInt64(0)
        self.epoch_outflow = UInt64(0)
        self.refund_epoch_start = UInt64(0)
        self.refund_epoch_outflow = UInt64(0)
        self.timelock_rounds = UInt64(0)
        self.pending_ready_round = UInt64(0)
        self.pending_threshold = UInt64(0)
        self.pending_count = UInt64(0)
        self.unpause_ready_round = UInt64(0)
        self.bootstrapped = UInt64(0)
        self.rotation_nonce = UInt64(0)
        self.guardian_epoch = UInt64(0)
        self.admin_nonce = UInt64(0)
        self.transfer_ttl = UInt64(0)
        self.fee_bps = UInt64(0)
        self.min_fee = UInt64(0)
        self.ops_reserve_cap = UInt64(0)
        self.ops_reserve_balance = UInt64(0)
        self.voi_liquidity_surplus = UInt64(0)
        self.ops_treasury = Global.zero_address
        self.voi_liquidity_treasury = Global.zero_address
        self.guardians = Box(Bytes, key=GUARDIAN_BOX)
        self.pending_guardians = Box(Bytes, key=PENDING_BOX)

    def clear_state_program(self) -> bool:
        return False

    @arc4.abimethod(create="require")
    def create(
        self,
        peer_usdc_asset_id: UInt64,
        local_genesis: Bytes,
        peer_genesis: Bytes,
        pauser: Account,
        per_tx_cap: UInt64,
        epoch_cap: UInt64,
        epoch_length: UInt64,
        timelock_rounds: UInt64,
        transfer_ttl: UInt64,
        recovery: Account,
    ) -> None:
        assert_safe_app_call()
        assert peer_usdc_asset_id > 0, "peer usdc asset id required"
        assert_create_params(
            local_genesis, peer_genesis, epoch_length, timelock_rounds, transfer_ttl
        )
        assert per_tx_cap > 0, "per_tx_cap required"
        assert epoch_cap >= per_tx_cap, "epoch_cap must cover per_tx_cap"
        assert pauser != Global.zero_address, "pauser required"
        # recovery may be the zero address, which disables recovery rotation.
        assert recovery != pauser, "recovery and pauser must differ"

        self.deployer = Txn.sender
        self.pauser = pauser
        self.recovery = recovery
        self.peer_usdc_asset_id = peer_usdc_asset_id
        self.local_genesis = local_genesis
        self.peer_genesis = peer_genesis
        self.per_tx_cap = per_tx_cap
        self.epoch_cap = epoch_cap
        self.wallet_hourly_cap = epoch_cap
        self.epoch_length = epoch_length
        self.epoch_start = Global.latest_timestamp
        self.refund_epoch_start = Global.latest_timestamp
        self.timelock_rounds = timelock_rounds
        self.transfer_ttl = transfer_ttl
        self.fee_bps = UInt64(DEFAULT_FEE_BPS)
        self.min_fee = UInt64(DEFAULT_MIN_FEE)

    @arc4.abimethod
    def bootstrap(
        self,
        mbr_payment: gtxn.PaymentTransaction,
        guardian_keys: Bytes,
        threshold: UInt64,
        acceptances: Bytes,
    ) -> UInt64:
        self._admin_preamble()
        ensure_budget(20_000)
        assert Txn.sender == self.deployer, "only deployer"
        assert self.bootstrapped == 0, "already bootstrapped"
        assert self.pending_ready_round == 0, "pending rotation must be empty"
        assert Global.group_size == 2, "bootstrap group size must be 2"
        assert Txn.group_index == 1, "bootstrap must be second"
        assert_safe_payment(mbr_payment)
        assert mbr_payment.sender == Txn.sender, "mbr sender"
        assert mbr_payment.receiver == Global.current_application_address, "mbr receiver"
        count = validate_guardian_set(guardian_keys, threshold)
        required_mbr = (
            Global.min_balance
            + Global.asset_create_min_balance
            + box_mbr(UInt64(1), guardian_keys.length)
        )
        assert mbr_payment.amount >= required_mbr, "insufficient bootstrap MBR"
        self.threshold = threshold
        self.guardian_count = count
        self.unpause_threshold = ceil_two_thirds(count)
        if self.unpause_threshold < threshold:
            self.unpause_threshold = threshold
        self.guardians.value = guardian_keys
        self._assert_guardians_accepted(acceptances)

        created = (
            itxn.AssetConfig(
                asset_name=b"Bridged USDC",
                unit_name=b"bUSDC",
                total=BRIDGED_TOTAL,
                decimals=USDC_DECIMALS,
                default_frozen=False,
                manager=Global.current_application_address,
                reserve=Global.current_application_address,
                freeze=Global.zero_address,
                clawback=Global.zero_address,
                url=b"https://voi.network",
                fee=0,
            )
            .submit()
            .created_asset
        )
        # Relinquish manager so freeze/clawback/reserve cannot be reintroduced.
        itxn.AssetConfig(
            config_asset=created,
            manager=Global.zero_address,
            reserve=Global.current_application_address,
            freeze=Global.zero_address,
            clawback=Global.zero_address,
            fee=0,
        ).submit()
        assert created.decimals == USDC_DECIMALS, "bridged decimals"
        assert created.total == BRIDGED_TOTAL, "bridged total"
        assert created.freeze == Global.zero_address, "freeze must be disabled"
        assert created.clawback == Global.zero_address, "clawback must be disabled"
        assert created.manager == Global.zero_address, "manager must be relinquished"
        self.bridged_asset_id = created.id
        self.bootstrapped = UInt64(1)
        return created.id

    @arc4.abimethod
    def set_peer_app(self, peer_app_id: UInt64) -> None:
        self._admin_preamble()
        assert Txn.sender == self.deployer, "only deployer"
        assert self.peer_app_id == 0, "peer app already set"
        assert peer_app_id > 0, "peer app id required"
        self.peer_app_id = peer_app_id

    @arc4.abimethod
    def mint(
        self,
        mbr_payment: gtxn.PaymentTransaction,
        src_app_id: UInt64,
        nonce: UInt64,
        recipient: Account,
        amount: UInt64,
        deadline: UInt64,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        self._live_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert self.peer_app_id > 0, "peer app not set"
        assert Global.group_size == 2, "mint group size must be 2"
        assert Txn.group_index == 1, "mint must be second"
        assert_safe_payment(mbr_payment)
        assert mbr_payment.sender == Txn.sender, "mbr sender"
        assert mbr_payment.receiver == Global.current_application_address, "mbr receiver"
        assert mbr_payment.amount >= CLAIM_WITH_WALLET_MBR, "insufficient claim box MBR"
        assert src_app_id == self.peer_app_id, "wrong source app id"
        assert amount > 0, "zero amount"
        assert recipient != Global.zero_address, "zero recipient"
        assert_wallet_not_flagged(recipient)
        assert Global.latest_timestamp <= deadline, "attestation expired"

        digest = transfer_digest(
            self.peer_genesis,
            self.local_genesis,
            src_app_id,
            Global.current_application_id.id,
            nonce,
            self.peer_usdc_asset_id,
            recipient,
            amount,
            deadline,
            self.guardian_epoch,
        )
        verify_m_of_n(
            digest,
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        consume_claim(digest, src_app_id, nonce)
        apply_wallet_rate_limit(
            recipient, amount, self.wallet_hourly_cap, self.epoch_length
        )
        start, outflow = apply_rate_limit(
            amount,
            self.per_tx_cap,
            self.epoch_cap,
            self.epoch_length,
            self.epoch_start,
            self.epoch_outflow,
        )
        self.epoch_start = start
        self.epoch_outflow = outflow
        self.total_minted = checked_add(self.total_minted, amount)
        asset = Asset(self.bridged_asset_id)
        assert self.total_minted <= asset.total, "mint exceeds supply"
        itxn.AssetTransfer(
            xfer_asset=asset,
            asset_receiver=recipient,
            asset_amount=amount,
            fee=0,
        ).submit()
        self._assert_reserve()
        log(b"MINT", digest)

    @arc4.abimethod
    def burn(
        self,
        mbr_payment: gtxn.PaymentTransaction,
        deposit: gtxn.AssetTransferTransaction,
        algorand_recipient: Account,
    ) -> UInt64:
        self._live_preamble()
        assert self.bootstrapped == 1, "not bootstrapped"
        assert self.peer_app_id > 0, "peer app not set"
        assert Global.group_size == 3, "burn group size must be 3"
        assert Txn.group_index == 2, "burn must be third"
        assert_safe_payment(mbr_payment)
        assert mbr_payment.sender == Txn.sender, "mbr sender"
        assert mbr_payment.receiver == Global.current_application_address, "mbr receiver"
        assert mbr_payment.amount >= LOCK_BOX_MBR, "insufficient transfer box MBR"
        assert_safe_asset_transfer(deposit)
        assert deposit.sender == Txn.sender, "burn sender"
        assert deposit.asset_receiver == Global.current_application_address, "burn receiver"
        assert deposit.xfer_asset.id == self.bridged_asset_id, "wrong burn asset"
        assert deposit.asset_amount > 0, "zero amount"
        assert deposit.asset_amount <= self.per_tx_cap, "per-transaction cap exceeded"
        assert algorand_recipient != Global.zero_address, "zero recipient"
        assert_wallet_not_flagged(Txn.sender)
        assert_wallet_not_flagged(algorand_recipient)

        gross_amount = deposit.asset_amount
        apply_wallet_rate_limit(
            Txn.sender, gross_amount, self.wallet_hourly_cap, self.epoch_length
        )
        fee = compute_bridge_fee(gross_amount, self.fee_bps, self.min_fee)
        net_amount = checked_sub(gross_amount, fee)
        self.ops_reserve_balance, self.voi_liquidity_surplus = accrue_bridge_fee(
            fee, self.ops_reserve_balance, self.ops_reserve_cap, self.voi_liquidity_surplus
        )
        # Circulating supply falls by the gross burn. Only net_amount leaves
        # total_minted so the retained fee tokens stay backed until withdrawn.
        self.total_minted = checked_sub(self.total_minted, net_amount)
        nonce = self.outbound_nonce
        self.outbound_nonce = checked_add(self.outbound_nonce, UInt64(1))
        deadline = record_transfer(
            nonce, Txn.sender, algorand_recipient, net_amount, self.transfer_ttl
        )
        self._assert_reserve()
        log(
            b"BURN",
            op.itob(nonce),
            algorand_recipient.bytes,
            op.itob(net_amount),
            op.itob(deadline),
        )
        return nonce

    @arc4.abimethod
    def refund(
        self,
        nonce: UInt64,
        refund_to: Account,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        """Return an expired, never-claimed burn.

        Refunds remain available while the bridge is paused so an incident
        cannot trap expired burns. `refund_to` defaults to the original
        sender when it is the zero address or the sender itself. A different
        fallback must be attested by the guardian quorum, which is how an
        opted-out sender still recovers the burn.

        The destination rejects the transfer after its deadline, so once guardians
        see that deadline pass there with the nonce unconsumed, it can never be
        claimed. This contract cannot see that itself, so a quorum must attest it.
        """
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        record, sender, amount = take_refund(nonce)
        recipient = refund_recipient(sender, refund_to)
        assert_wallet_not_flagged(sender)
        if recipient != sender:
            assert_wallet_not_flagged(recipient)
        verify_m_of_n(
            admin_digest(
                UInt64(MSG_REFUND),
                self.guardian_epoch,
                op.itob(nonce) + record + recipient.bytes,
            ),
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        apply_wallet_rate_limit(
            recipient, amount, self.wallet_hourly_cap, self.epoch_length
        )
        self.refund_epoch_start, self.refund_epoch_outflow = apply_rate_limit(
            amount,
            self.per_tx_cap,
            self.epoch_cap,
            self.epoch_length,
            self.refund_epoch_start,
            self.refund_epoch_outflow,
        )
        self.total_minted = checked_add(self.total_minted, amount)
        itxn.AssetTransfer(
            xfer_asset=Asset(self.bridged_asset_id),
            asset_receiver=recipient,
            asset_amount=amount,
            fee=0,
        ).submit()
        itxn.Payment(receiver=sender, amount=TRANSFER_BOX_MBR, fee=0).submit()
        self._assert_reserve()
        log(b"REFUND", op.itob(nonce), recipient.bytes)

    @arc4.abimethod
    def cleanup_claimed_transfer(
        self,
        nonce: UInt64,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        """Delete a claimed transfer box and return its MBR to the original sender.

        Guardians sign only after they see the destination nonce consumed.
        Deleting the box is the replay guard: a second cleanup finds nothing.
        """
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        record, sender = take_claimed_transfer(nonce)
        verify_m_of_n(
            admin_digest(
                UInt64(MSG_CLEANUP_TRANSFER),
                self.guardian_epoch,
                op.itob(nonce) + record,
            ),
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        itxn.Payment(receiver=sender, amount=TRANSFER_BOX_MBR, fee=0).submit()
        log(b"CLEANUP", op.itob(nonce))

    @arc4.abimethod
    def pause(self) -> None:
        self._admin_preamble()
        assert Txn.sender == self.pauser, "only pauser"
        self.paused = UInt64(1)
        self.unpause_ready_round = UInt64(0)

    @arc4.abimethod
    def propose_unpause(self) -> None:
        self._admin_preamble()
        assert self.bootstrapped == 1, "not bootstrapped"
        assert Txn.sender == self.pauser, "only pauser"
        assert self.paused == 1, "not paused"
        assert self.unpause_ready_round == 0, "unpause already proposed"
        self.unpause_ready_round = Global.round + self.timelock_rounds

    @arc4.abimethod
    def guardian_propose_unpause(self, guardian_indices: Bytes, signatures: Bytes) -> None:
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert self.paused == 1, "not paused"
        assert self.unpause_ready_round == 0, "unpause already proposed"
        digest = admin_digest(
            UInt64(MSG_GUARDIAN_PROPOSE_UNPAUSE),
            self.guardian_epoch,
            op.itob(self.admin_nonce),
        )
        verify_m_of_n(
            digest,
            guardian_indices,
            signatures,
            self.guardian_count,
            self.unpause_threshold,
        )
        self.unpause_ready_round = Global.round + self.timelock_rounds
        self.admin_nonce = checked_add(self.admin_nonce, UInt64(1))

    @arc4.abimethod
    def execute_unpause(self, guardian_indices: Bytes, signatures: Bytes) -> None:
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert self.paused == 1, "not paused"
        assert self.unpause_ready_round > 0, "unpause not proposed"
        assert Global.round >= self.unpause_ready_round, "unpause timelock active"
        digest = admin_digest(
            UInt64(MSG_UNPAUSE),
            self.guardian_epoch,
            op.itob(self.unpause_ready_round),
        )
        verify_m_of_n(
            digest,
            guardian_indices,
            signatures,
            self.guardian_count,
            self.unpause_threshold,
        )
        self.paused = UInt64(0)
        self.unpause_ready_round = UInt64(0)

    @arc4.abimethod
    def set_pauser(
        self,
        new_pauser: Account,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert new_pauser != Global.zero_address, "pauser required"
        assert new_pauser != self.recovery, "recovery and pauser must differ"
        digest = admin_digest(
            UInt64(MSG_SET_PAUSER),
            self.guardian_epoch,
            op.itob(self.admin_nonce) + new_pauser.bytes,
        )
        verify_m_of_n(
            digest,
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        self.pauser = new_pauser
        self.admin_nonce = checked_add(self.admin_nonce, UInt64(1))

    @arc4.abimethod
    def set_recovery(
        self,
        new_recovery: Account,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        """Replace the recovery account, or disable it with the zero address."""
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert new_recovery != self.pauser, "recovery and pauser must differ"
        verify_m_of_n(
            admin_digest(
                UInt64(MSG_SET_RECOVERY),
                self.guardian_epoch,
                op.itob(self.admin_nonce) + new_recovery.bytes,
            ),
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        self.recovery = new_recovery
        self.admin_nonce = checked_add(self.admin_nonce, UInt64(1))

    @arc4.abimethod
    def flag_wallet(
        self,
        mbr_payment: gtxn.PaymentTransaction,
        wallet: Account,
        reason: Bytes,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert Global.group_size == 2, "flag group size must be 2"
        assert Txn.group_index == 1, "flag must be second"
        assert_safe_payment(mbr_payment)
        assert mbr_payment.sender == Txn.sender, "mbr sender"
        assert mbr_payment.receiver == Global.current_application_address, "mbr receiver"
        assert mbr_payment.amount >= FLAG_BOX_MBR, "insufficient flag box MBR"
        verify_m_of_n(
            admin_digest(
                UInt64(MSG_FLAG_WALLET),
                self.guardian_epoch,
                op.itob(self.admin_nonce) + wallet.bytes + reason,
            ),
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        write_wallet_flag(wallet, reason)
        self.admin_nonce = checked_add(self.admin_nonce, UInt64(1))
        log(b"FLAG", wallet.bytes, reason)

    @arc4.abimethod
    def unflag_wallet(
        self,
        wallet: Account,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        verify_m_of_n(
            admin_digest(
                UInt64(MSG_UNFLAG_WALLET),
                self.guardian_epoch,
                op.itob(self.admin_nonce) + wallet.bytes,
            ),
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        clear_wallet_flag(wallet)
        self.admin_nonce = checked_add(self.admin_nonce, UInt64(1))
        log(b"UNFLAG", wallet.bytes)

    @arc4.abimethod
    def set_fee_config(
        self,
        fee_bps: UInt64,
        min_fee: UInt64,
        ops_reserve_cap: UInt64,
        ops_treasury: Account,
        voi_liquidity_treasury: Account,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert fee_bps <= MAX_FEE_BPS, "fee_bps exceeds protocol ceiling"
        assert min_fee <= MAX_MIN_FEE, "min_fee exceeds protocol ceiling"
        verify_m_of_n(
            admin_digest(
                UInt64(MSG_SET_FEE_CONFIG),
                self.guardian_epoch,
                op.itob(self.admin_nonce)
                + op.itob(fee_bps)
                + op.itob(min_fee)
                + op.itob(ops_reserve_cap)
                + ops_treasury.bytes
                + voi_liquidity_treasury.bytes,
            ),
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        self.fee_bps = fee_bps
        self.min_fee = min_fee
        self.ops_reserve_cap = ops_reserve_cap
        self.ops_reserve_balance, self.voi_liquidity_surplus = apply_ops_reserve_cap(
            self.ops_reserve_balance, ops_reserve_cap, self.voi_liquidity_surplus
        )
        self.ops_treasury = ops_treasury
        self.voi_liquidity_treasury = voi_liquidity_treasury
        self.admin_nonce = checked_add(self.admin_nonce, UInt64(1))
        log(b"FEECFG", op.itob(fee_bps), op.itob(min_fee), op.itob(ops_reserve_cap))

    @arc4.abimethod
    def withdraw_ops_reserve(
        self,
        amount: UInt64,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert amount > 0, "zero amount"
        assert amount <= self.ops_reserve_balance, "ops reserve exceeded"
        assert self.ops_treasury != Global.zero_address, "ops treasury required"
        assert_wallet_not_flagged(self.ops_treasury)
        verify_m_of_n(
            admin_digest(
                UInt64(MSG_WITHDRAW_OPS_RESERVE),
                self.guardian_epoch,
                op.itob(self.admin_nonce) + op.itob(amount),
            ),
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        self.ops_reserve_balance = checked_sub(self.ops_reserve_balance, amount)
        itxn.AssetTransfer(
            xfer_asset=Asset(self.bridged_asset_id),
            asset_receiver=self.ops_treasury,
            asset_amount=amount,
            fee=0,
        ).submit()
        self.admin_nonce = checked_add(self.admin_nonce, UInt64(1))
        self._assert_reserve()
        log(b"OPSWD", self.ops_treasury.bytes, op.itob(amount))

    @arc4.abimethod
    def sweep_voi_liquidity(self) -> None:
        """Permissionlessly send the entire Voi liquidity surplus to the configured treasury."""
        self._admin_preamble()
        assert self.bootstrapped == 1, "not bootstrapped"
        amount = self.voi_liquidity_surplus
        assert amount > 0, "no voi liquidity surplus"
        assert self.voi_liquidity_treasury != Global.zero_address, "voi liquidity treasury required"
        assert_wallet_not_flagged(self.voi_liquidity_treasury)
        self.voi_liquidity_surplus = UInt64(0)
        itxn.AssetTransfer(
            xfer_asset=Asset(self.bridged_asset_id),
            asset_receiver=self.voi_liquidity_treasury,
            asset_amount=amount,
            fee=0,
        ).submit()
        self._assert_reserve()
        log(b"VOISWEEP", self.voi_liquidity_treasury.bytes, op.itob(amount))

    @arc4.abimethod
    def propose_rotation(
        self,
        mbr_payment: gtxn.PaymentTransaction,
        new_guardian_keys: Bytes,
        new_threshold: UInt64,
        expiry_round: UInt64,
        guardian_indices: Bytes,
        signatures: Bytes,
    ) -> None:
        ensure_budget(20_000)
        assert Global.round <= expiry_round, "rotation attestation expired"
        assert expiry_round <= Global.round + MAX_PROPOSAL_LIFETIME_ROUNDS, "rotation expiry too far"
        self._queue_rotation(mbr_payment, new_guardian_keys, new_threshold, self.timelock_rounds)
        digest = admin_digest(
            UInt64(MSG_ROTATE),
            self.guardian_epoch,
            op.itob(self.rotation_nonce)
            + op.itob(expiry_round)
            + new_guardian_keys
            + op.itob(new_threshold),
        )
        verify_m_of_n(
            digest,
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )

    @arc4.abimethod
    def recovery_propose_rotation(
        self,
        mbr_payment: gtxn.PaymentTransaction,
        new_guardian_keys: Bytes,
        new_threshold: UInt64,
    ) -> None:
        """Propose replacing a lost guardian quorum. A live quorum can cancel_rotation."""
        ensure_budget(5_000)
        assert self.recovery != Global.zero_address, "recovery disabled"
        assert Txn.sender == self.recovery, "only recovery"
        self._queue_rotation(
            mbr_payment,
            new_guardian_keys,
            new_threshold,
            self.timelock_rounds * RECOVERY_DELAY_MULTIPLIER,
        )
        log(b"RECOVERY", op.itob(self.pending_ready_round))

    @arc4.abimethod
    def execute_rotation(self, mbr_payment: gtxn.PaymentTransaction, acceptances: Bytes) -> None:
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert self.pending_ready_round > 0, "no pending rotation"
        assert Global.round >= self.pending_ready_round, "rotation timelock active"
        assert Global.group_size == 2, "rotation group size must be 2"
        assert Txn.group_index == 1, "rotation must be second"
        assert_safe_payment(mbr_payment)
        assert mbr_payment.sender == Txn.sender, "mbr sender"
        assert mbr_payment.receiver == Global.current_application_address, "mbr receiver"
        new_keys = self.pending_guardians.value
        old_keys = self.guardians.value
        new_mbr = box_mbr(UInt64(1), new_keys.length)
        old_mbr = box_mbr(UInt64(1), old_keys.length)
        pending_mbr = box_mbr(UInt64(1), new_keys.length)
        required_mbr = UInt64(0)
        if new_mbr > old_mbr + pending_mbr:
            required_mbr = new_mbr - old_mbr - pending_mbr
        assert mbr_payment.amount >= required_mbr, "insufficient rotation MBR"
        self.guardians.value = new_keys
        self.threshold = self.pending_threshold
        self.guardian_count = self.pending_count
        self.unpause_threshold = ceil_two_thirds(self.guardian_count)
        if self.unpause_threshold < self.threshold:
            self.unpause_threshold = self.threshold
        del self.pending_guardians.value
        self.pending_ready_round = UInt64(0)
        self.pending_threshold = UInt64(0)
        self.pending_count = UInt64(0)
        self.rotation_nonce = checked_add(self.rotation_nonce, UInt64(1))
        self.guardian_epoch = checked_add(self.guardian_epoch, UInt64(1))
        self._assert_guardians_accepted(acceptances)

    @arc4.abimethod
    def cancel_rotation(self, guardian_indices: Bytes, signatures: Bytes) -> None:
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert self.pending_ready_round > 0, "no pending rotation"
        digest = admin_digest(
            UInt64(MSG_CANCEL_ROTATE),
            self.guardian_epoch,
            op.itob(self.rotation_nonce)
            + op.itob(self.pending_ready_round)
            + op.sha512_256(self.pending_guardians.value),
        )
        verify_m_of_n(
            digest,
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        del self.pending_guardians.value
        self.pending_ready_round = UInt64(0)
        self.pending_threshold = UInt64(0)
        self.pending_count = UInt64(0)
        self.rotation_nonce = checked_add(self.rotation_nonce, UInt64(1))

    @arc4.abimethod(readonly=True)
    def get_total_minted(self) -> UInt64:
        return self.total_minted

    @arc4.abimethod(readonly=True)
    def get_outbound_nonce(self) -> UInt64:
        return self.outbound_nonce

    @arc4.abimethod(readonly=True)
    def get_bridged_asset_id(self) -> UInt64:
        return self.bridged_asset_id

    @arc4.abimethod(readonly=True)
    def get_paused(self) -> UInt64:
        return self.paused

    @arc4.abimethod(readonly=True)
    def get_peer_app_id(self) -> UInt64:
        return self.peer_app_id

    @arc4.abimethod(readonly=True)
    def get_per_tx_cap(self) -> UInt64:
        return self.per_tx_cap

    @arc4.abimethod(readonly=True)
    def get_epoch_cap(self) -> UInt64:
        return self.epoch_cap

    @arc4.abimethod(readonly=True)
    def get_wallet_hourly_cap(self) -> UInt64:
        return self.wallet_hourly_cap

    @arc4.abimethod(readonly=True)
    def get_epoch_length(self) -> UInt64:
        return self.epoch_length

    @arc4.abimethod(readonly=True)
    def is_wallet_flagged(self, wallet: Account) -> bool:
        flagged, _ts, _reason = wallet_flag_record(wallet)
        return flagged

    @arc4.abimethod(readonly=True)
    def get_wallet_flag(self, wallet: Account) -> tuple[bool, UInt64, Bytes]:
        return wallet_flag_record(wallet)

    @arc4.abimethod(readonly=True)
    def get_threshold(self) -> UInt64:
        return self.threshold

    @arc4.abimethod(readonly=True)
    def get_guardian_count(self) -> UInt64:
        return self.guardian_count

    @arc4.abimethod(readonly=True)
    def get_bootstrapped(self) -> UInt64:
        return self.bootstrapped

    @arc4.abimethod(readonly=True)
    def get_rotation_nonce(self) -> UInt64:
        return self.rotation_nonce

    @arc4.abimethod(readonly=True)
    def get_guardian_epoch(self) -> UInt64:
        return self.guardian_epoch

    @arc4.abimethod(readonly=True)
    def get_transfer_ttl(self) -> UInt64:
        return self.transfer_ttl

    @arc4.abimethod(readonly=True)
    def get_admin_nonce(self) -> UInt64:
        return self.admin_nonce

    @arc4.abimethod(readonly=True)
    def get_fee_bps(self) -> UInt64:
        return self.fee_bps

    @arc4.abimethod(readonly=True)
    def get_min_fee(self) -> UInt64:
        return self.min_fee

    @arc4.abimethod(readonly=True)
    def get_ops_reserve_cap(self) -> UInt64:
        return self.ops_reserve_cap

    @arc4.abimethod(readonly=True)
    def get_ops_reserve_balance(self) -> UInt64:
        return self.ops_reserve_balance

    @arc4.abimethod(readonly=True)
    def get_voi_liquidity_surplus(self) -> UInt64:
        return self.voi_liquidity_surplus

    @arc4.abimethod(readonly=True)
    def get_ops_treasury(self) -> Account:
        return self.ops_treasury

    @arc4.abimethod(readonly=True)
    def get_voi_liquidity_treasury(self) -> Account:
        return self.voi_liquidity_treasury

    @subroutine
    def _queue_rotation(
        self,
        mbr_payment: gtxn.PaymentTransaction,
        new_guardian_keys: Bytes,
        new_threshold: UInt64,
        delay: UInt64,
    ) -> None:
        self._admin_preamble()
        assert self.bootstrapped == 1, "not bootstrapped"
        assert self.pending_ready_round == 0, "rotation already pending"
        assert Global.group_size == 2, "rotation propose group size must be 2"
        assert Txn.group_index == 1, "rotation propose must be second"
        assert_safe_payment(mbr_payment)
        assert mbr_payment.sender == Txn.sender, "mbr sender"
        assert mbr_payment.receiver == Global.current_application_address, "mbr receiver"
        required_mbr = box_mbr(UInt64(1), new_guardian_keys.length)
        assert mbr_payment.amount >= required_mbr, "insufficient rotation propose MBR"
        self.pending_count = validate_guardian_set(new_guardian_keys, new_threshold)
        self.pending_guardians.value = new_guardian_keys
        self.pending_threshold = new_threshold
        self.pending_ready_round = Global.round + delay

    @subroutine
    def _assert_guardians_accepted(self, acceptances: Bytes) -> None:
        """Every installed guardian must sign, proving each key exists and works.

        Runs after the new set, epoch, and nonce are stored. A mistyped or lost
        key would otherwise count toward the set and could strand the bridge.
        """
        indices = op.extract(Bytes(b"\x00\x01\x02\x03\x04\x05\x06"), 0, self.guardian_count)
        verify_m_of_n(
            admin_digest(
                UInt64(MSG_ACCEPT_GUARDIANS),
                self.guardian_epoch,
                op.itob(self.rotation_nonce) + self.guardians.value + op.itob(self.threshold),
            ),
            indices,
            acceptances,
            self.guardian_count,
            self.guardian_count,
        )

    @subroutine
    def _admin_preamble(self) -> None:
        assert_safe_app_call()
        assert_local_genesis(self.local_genesis)

    @subroutine
    def _live_preamble(self) -> None:
        self._admin_preamble()
        assert self.paused == 0, "bridge paused"

    @subroutine
    def _assert_reserve(self) -> None:
        # Unsolicited bUSDC transfers to the application address reduce
        # circulating supply without changing total_minted. Solvency is
        # circulating <= total_minted, which cannot be griefed by donations.
        asset = Asset(self.bridged_asset_id)
        reserve = asset.balance(Global.current_application_address)
        circulating = checked_sub(asset.total, reserve)
        assert circulating <= self.total_minted, "bridged supply exceeds minted"
