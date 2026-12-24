import { describe, expect, it } from 'vitest'
import algosdk from 'algosdk'
import { isValidAvmAddress, validateRecipient } from '../lib/address'
import { ZERO_ADDRESS } from '../lib/protocol'

describe('Algorand/Voi address validation', () => {
  it('accepts checksummed AVM addresses via algosdk.isValidAddress', () => {
    const generated = algosdk.generateAccount().addr.toString()
    expect(algosdk.isValidAddress(generated)).toBe(true)
    expect(isValidAvmAddress(generated)).toBe(true)
    expect(validateRecipient(generated)).toEqual({ ok: true, address: generated })
  })

  it('rejects malformed, truncated, and empty addresses', () => {
    expect(isValidAvmAddress('')).toBe(false)
    expect(isValidAvmAddress('not-an-address')).toBe(false)
    expect(isValidAvmAddress('A'.repeat(58))).toBe(false)
    expect(validateRecipient('').ok).toBe(false)
    expect(validateRecipient('VOI123').ok).toBe(false)
  })

  it('rejects the zero address as a bridge recipient', () => {
    expect(algosdk.isValidAddress(ZERO_ADDRESS)).toBe(true)
    const result = validateRecipient(ZERO_ADDRESS)
    expect(result.ok).toBe(false)
  })
})
