import { describe, expect, it } from 'vitest'
import {
  formatEpochLength,
  refillBucket,
  remainingBucketCapacity,
  validateBridgePreconditions,
  validateClaimPreconditions,
} from '../lib/caps'

const live = {
  paused: false,
  bootstrapped: true,
  peerAppId: 42n,
  perTxCap: 10_000_000n,
  walletHourlyCap: 10_000_000n,
}

describe('per_tx_cap, hourly caps, and live contract checks', () => {
  it('accepts an amount at the $10 cap', () => {
    expect(validateBridgePreconditions({ ...live, amount: 10_000_000n })).toEqual({ ok: true })
  })

  it('rejects amounts above per_tx_cap or wallet_hourly_cap', () => {
    const overTx = validateBridgePreconditions({ ...live, amount: 10_000_001n })
    expect(overTx.ok).toBe(false)
    if (!overTx.ok) expect(overTx.error).toMatch(/per_tx_cap/)
    const overWallet = validateBridgePreconditions({
      ...live,
      amount: 9_000_000n,
      walletHourlyCap: 8_000_000n,
    })
    expect(overWallet.ok).toBe(false)
    if (!overWallet.ok) expect(overWallet.error).toMatch(/wallet_hourly_cap/)
  })

  it('rejects zero amounts, pause, missing bootstrap, unset peer app, and flagged wallets', () => {
    expect(validateBridgePreconditions({ ...live, amount: 0n }).ok).toBe(false)
    expect(validateBridgePreconditions({ ...live, amount: 1n, paused: true }).ok).toBe(false)
    expect(validateBridgePreconditions({ ...live, amount: 1n, bootstrapped: false }).ok).toBe(false)
    expect(validateBridgePreconditions({ ...live, amount: 1n, peerAppId: 0n }).ok).toBe(false)
    const flagged = validateBridgePreconditions({ ...live, amount: 1n, walletFlagged: true })
    expect(flagged.ok).toBe(false)
    if (!flagged.ok) expect(flagged.error).toMatch(/flagged/)
  })

  it('treats epoch_length as seconds and refills the leaky bucket linearly', () => {
    expect(formatEpochLength(3_600n)).toBe('3600 seconds (1 hour)')
    const half = refillBucket({
      epochCap: 10_000_000n,
      epochLength: 3_600n,
      lastTs: 1_000n,
      used: 10_000_000n,
      now: 2_800n,
    })
    expect(half.used).toBe(5_000_000n)
    expect(
      remainingBucketCapacity({
        epochCap: 10_000_000n,
        epochLength: 3_600n,
        lastTs: 1_000n,
        used: 10_000_000n,
        now: 4_600n,
      }),
    ).toBe(10_000_000n)
  })

  it('blocks claims when the connected wallet or recipient is flagged', () => {
    expect(
      validateClaimPreconditions({
        amount: 1n,
        perTxCap: 10_000_000n,
        paused: false,
        bootstrapped: true,
        activeWalletFlagged: true,
      }).some((item) => item.includes('flagged')),
    ).toBe(true)
    expect(
      validateClaimPreconditions({
        amount: 1n,
        perTxCap: 10_000_000n,
        paused: false,
        bootstrapped: true,
        recipientFlagged: true,
      }).some((item) => item.includes('recipient')),
    ).toBe(true)
  })
})
