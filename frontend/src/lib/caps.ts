export type CapCheckInput = {
  amount: bigint
  perTxCap: bigint
  paused: boolean
  bootstrapped: boolean
  peerAppId: bigint
}

export type CapCheckResult = { ok: true } | { ok: false; error: string }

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
  if (input.amount <= 0n) {
    return { ok: false, error: 'amount must be greater than zero' }
  }
  if (input.perTxCap <= 0n) {
    return { ok: false, error: 'per_tx_cap is not configured on chain' }
  }
  if (input.amount > input.perTxCap) {
    return { ok: false, error: 'amount exceeds on-chain per_tx_cap' }
  }
  return { ok: true }
}
