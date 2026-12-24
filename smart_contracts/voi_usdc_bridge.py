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
    CLAIM_BOX_MBR,
    GUARDIAN_BOX,
    MSG_CANCEL_ROTATE,
    MSG_GUARDIAN_PROPOSE_UNPAUSE,
    MSG_ROTATE,
    MSG_SET_PAUSER,
    MSG_UNPAUSE,
    PENDING_BOX,
    USDC_DECIMALS,
    admin_digest,
    apply_rate_limit,
    assert_create_params,
    assert_local_genesis,
    assert_safe_app_call,
    assert_safe_asset_transfer,
    assert_safe_payment,
    box_mbr,
    ceil_two_thirds,
    checked_add,
    checked_sub,
    consume_claim,
    transfer_digest,
    validate_guardian_set,
    verify_m_of_n,
)

# 10 billion USDC at 6 decimals. Fits in uint64 and caps bridged supply.
BRIDGED_TOTAL = 10_000_000_000_000_000


class VoiUsdcBridge(ARC4Contract):
    def __init__(self) -> None:
        self.deployer = Global.zero_address
        self.pauser = Global.zero_address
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
        self.epoch_length = UInt64(0)
        self.epoch_start = UInt64(0)
        self.epoch_outflow = UInt64(0)
        self.timelock_rounds = UInt64(0)
        self.pending_ready_round = UInt64(0)
        self.pending_threshold = UInt64(0)
        self.pending_count = UInt64(0)
        self.unpause_ready_round = UInt64(0)
        self.bootstrapped = UInt64(0)
        self.rotation_nonce = UInt64(0)
        self.guardian_epoch = UInt64(0)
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
    ) -> None:
        assert_safe_app_call()
        assert peer_usdc_asset_id > 0, "peer usdc asset id required"
        assert_create_params(local_genesis, peer_genesis, epoch_length, timelock_rounds)
        assert per_tx_cap > 0, "per_tx_cap required"
        assert epoch_cap >= per_tx_cap, "epoch_cap must cover per_tx_cap"
        assert pauser != Global.zero_address, "pauser required"

        self.deployer = Txn.sender
        self.pauser = pauser
        self.peer_usdc_asset_id = peer_usdc_asset_id
        self.local_genesis = local_genesis
        self.peer_genesis = peer_genesis
        self.per_tx_cap = per_tx_cap
        self.epoch_cap = epoch_cap
        self.epoch_length = epoch_length
        self.epoch_start = Global.round
        self.timelock_rounds = timelock_rounds

    @arc4.abimethod
    def bootstrap(
        self,
        mbr_payment: gtxn.PaymentTransaction,
        guardian_keys: Bytes,
        threshold: UInt64,
    ) -> UInt64:
        self._admin_preamble()
        ensure_budget(5_000)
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
        expiry_round: UInt64,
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
        assert mbr_payment.amount >= CLAIM_BOX_MBR, "insufficient claim box MBR"
        assert src_app_id == self.peer_app_id, "wrong source app id"
        assert amount > 0, "zero amount"
        assert recipient != Global.zero_address, "zero recipient"
        assert Global.round <= expiry_round, "attestation expired"

        digest = transfer_digest(
            self.peer_genesis,
            self.local_genesis,
            src_app_id,
            Global.current_application_id.id,
            nonce,
            self.peer_usdc_asset_id,
            recipient,
            amount,
            expiry_round,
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
        deposit: gtxn.AssetTransferTransaction,
        algorand_recipient: Account,
    ) -> UInt64:
        self._live_preamble()
        assert self.bootstrapped == 1, "not bootstrapped"
        assert self.peer_app_id > 0, "peer app not set"
        assert Global.group_size == 2, "burn group size must be 2"
        assert Txn.group_index == 1, "burn must be second"
        assert_safe_asset_transfer(deposit)
        assert deposit.sender == Txn.sender, "burn sender"
        assert deposit.asset_receiver == Global.current_application_address, "burn receiver"
        assert deposit.xfer_asset.id == self.bridged_asset_id, "wrong burn asset"
        assert deposit.asset_amount > 0, "zero amount"
        assert deposit.asset_amount <= self.per_tx_cap, "per-transaction cap exceeded"
        assert algorand_recipient != Global.zero_address, "zero recipient"

        amount = deposit.asset_amount
        self.total_minted = checked_sub(self.total_minted, amount)
        nonce = self.outbound_nonce
        self.outbound_nonce = checked_add(self.outbound_nonce, UInt64(1))
        self._assert_reserve()
        log(
            b"BURN",
            op.itob(nonce),
            algorand_recipient.bytes,
            op.itob(amount),
        )
        return nonce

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
            Bytes(b""),
        )
        verify_m_of_n(
            digest,
            guardian_indices,
            signatures,
            self.guardian_count,
            self.unpause_threshold,
        )
        self.unpause_ready_round = Global.round + self.timelock_rounds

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
        digest = admin_digest(
            UInt64(MSG_SET_PAUSER),
            self.guardian_epoch,
            new_pauser.bytes,
        )
        verify_m_of_n(
            digest,
            guardian_indices,
            signatures,
            self.guardian_count,
            self.threshold,
        )
        self.pauser = new_pauser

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
        self._admin_preamble()
        ensure_budget(20_000)
        assert self.bootstrapped == 1, "not bootstrapped"
        assert self.pending_ready_round == 0, "rotation already pending"
        assert Global.group_size == 2, "rotation propose group size must be 2"
        assert Txn.group_index == 1, "rotation propose must be second"
        assert_safe_payment(mbr_payment)
        assert mbr_payment.sender == Txn.sender, "mbr sender"
        assert mbr_payment.receiver == Global.current_application_address, "mbr receiver"
        assert Global.round <= expiry_round, "rotation attestation expired"
        count = validate_guardian_set(new_guardian_keys, new_threshold)
        required_mbr = box_mbr(UInt64(1), new_guardian_keys.length)
        assert mbr_payment.amount >= required_mbr, "insufficient rotation propose MBR"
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
        self.pending_guardians.value = new_guardian_keys
        self.pending_threshold = new_threshold
        self.pending_count = count
        self.pending_ready_round = Global.round + self.timelock_rounds

    @arc4.abimethod
    def execute_rotation(self, mbr_payment: gtxn.PaymentTransaction) -> None:
        self._admin_preamble()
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
