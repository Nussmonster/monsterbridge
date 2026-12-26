export type CapCheckInput = {
  amount: bigint
  perTxCap: bigint
  paused: boolean
  bootstrapped: boolean
  peerAppId: bigint
  walletHourlyCap?: bigint
  epochCap?: bigint
  walletFlagged?: boolean
  recipientFlagged?: boolean
}

export type CapCheckResult = { ok: true } | { ok: false; error: string }

export type LeakyBucketState = {
  epochCap: bigint
  epochLength: bigint
  lastTs: bigint
  used: bigint
  now: bigint
}

export function validateBridgePreconditions(input: CapCheckInput): CapCheckResult {
  if (!input.bootstrapped) {
    return { ok: false, error: 'contract is not bootstrapped' }
  }
  if (input.paused) {
    return { ok: false, error: 'bridge is paused' }
  }
  if (input.peerAppId <= 0n) {
    return { ok: false, error: 'peer app id is not set' }
  }
  if (input.walletFlagged) {
    return { ok: false, error: 'connected wallet is flagged and cannot lock or burn' }
  }
  if (input.recipientFlagged) {
    return { ok: false, error: 'destination recipient is flagged and cannot receive a lock or burn' }
  }
  if (input.amount <= 0n) {
    return { ok: false, error: 'amount must be greater than zero' }
  }
  if (input.perTxCap <= 0n) {
    return { ok: false, error: 'per_tx_cap is not configured on chain' }
  }
  if (input.amount > input.perTxCap) {
    return { ok: false, error: 'amount exceeds on-chain per_tx_cap' }
  }
  if (input.walletHourlyCap !== undefined) {
    if (input.walletHourlyCap <= 0n) {
      return { ok: false, error: 'wallet_hourly_cap is not configured on chain' }
    }
    if (input.amount > input.walletHourlyCap) {
      return { ok: false, error: 'amount exceeds on-chain wallet_hourly_cap' }
    }
  }
  if (input.epochCap !== undefined) {
    if (input.epochCap <= 0n) {
      return { ok: false, error: 'epoch_cap is not configured on chain' }
    }
    if (input.amount > input.epochCap) {
      return { ok: false, error: 'amount exceeds on-chain epoch_cap' }
    }
  }
  return { ok: true }
}

export function validateClaimPreconditions(input: {
  amount: bigint
  perTxCap: bigint
  epochCap?: bigint
  walletHourlyCap?: bigint
  paused: boolean
  bootstrapped: boolean
  recipientFlagged?: boolean
  activeWalletFlagged?: boolean
}): string[] {
  const errors: string[] = []
  if (!input.bootstrapped) errors.push('destination contract is not bootstrapped')
  if (input.paused) errors.push('destination contract is paused')
  if (input.activeWalletFlagged) {
    errors.push('connected wallet is flagged and cannot submit lock, burn, claim, or refund')
  }
  if (input.recipientFlagged) {
    errors.push('claim recipient is flagged and cannot receive mint or release')
  }
  if (input.perTxCap > 0n && input.amount > input.perTxCap) {
    errors.push('amount exceeds destination per_tx_cap')
  }
  if (input.epochCap !== undefined && input.epochCap > 0n && input.amount > input.epochCap) {
    errors.push('amount exceeds destination epoch_cap')
  }
  if (
    input.walletHourlyCap !== undefined &&
    input.walletHourlyCap > 0n &&
    input.amount > input.walletHourlyCap
  ) {
    errors.push('amount exceeds destination wallet_hourly_cap')
  }
  return errors
}

/**
 * Linear leaky-bucket refill using timestamps in seconds.
 * Matches smart_contracts/common.py refill_bucket: floor(elapsed * cap / length).
 */
export function refillBucket(state: LeakyBucketState): { lastTs: bigint; used: bigint } {
  if (state.epochLength <= 0n) {
    throw new Error('epoch_length required')
  }
  if (state.used === 0n) {
    return { lastTs: state.now, used: 0n }
  }
  if (state.now < state.lastTs) {
    throw new Error('timestamp moved backwards')
  }
  const elapsed = state.now - state.lastTs
  if (elapsed >= state.epochLength) {
    return { lastTs: state.now, used: 0n }
  }
  if (elapsed > 0n) {
    const refilled = (elapsed * state.epochCap) / state.epochLength
    if (refilled >= state.used) {
      return { lastTs: state.now, used: 0n }
    }
    if (refilled > 0n) {
      return { lastTs: state.now, used: state.used - refilled }
    }
  }
  return { lastTs: state.lastTs, used: state.used }
}

export function remainingBucketCapacity(state: LeakyBucketState): bigint {
  const refilled = refillBucket(state)
  return state.epochCap > refilled.used ? state.epochCap - refilled.used : 0n
}

export function formatEpochLength(seconds: bigint | null): string {
  if (seconds === null) return '—'
  if (seconds === 3_600n) return '3600 seconds (1 hour)'
  return `${seconds.toString()} seconds`
}
