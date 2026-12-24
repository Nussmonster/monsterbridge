import { describe, expect, it } from 'vitest'
import { validateBridgePreconditions } from '../lib/caps'

const live = {
  paused: false,
  bootstrapped: true,
  peerAppId: 42n,
  perTxCap: 1_000_000n,
}

describe('per_tx_cap and live contract checks', () => {
  it('accepts an amount at the cap', () => {
    expect(validateBridgePreconditions({ ...live, amount: 1_000_000n })).toEqual({ ok: true })
  })

  it('rejects amounts above per_tx_cap', () => {
    const result = validateBridgePreconditions({ ...live, amount: 1_000_001n })
    expect(result.ok).toBe(false)
    if (!result.ok) expect(result.error).toMatch(/per_tx_cap/)
  })

  it('rejects zero amounts, pause, missing bootstrap, and unset peer app', () => {
    expect(validateBridgePreconditions({ ...live, amount: 0n }).ok).toBe(false)
    expect(validateBridgePreconditions({ ...live, amount: 1n, paused: true }).ok).toBe(false)
    expect(validateBridgePreconditions({ ...live, amount: 1n, bootstrapped: false }).ok).toBe(false)
    expect(validateBridgePreconditions({ ...live, amount: 1n, peerAppId: 0n }).ok).toBe(false)
  })
})
