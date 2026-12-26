import { describe, expect, it } from 'vitest'
import {
  computeBridgeFee,
  formatMicroUsdc,
  netAfterBridgeFee,
  parseMicroAmount,
  parseUsdcToMicro,
} from '../lib/amounts'

describe('6-decimal BigInt micro-USDC parsing', () => {
  it('parses whole and fractional amounts without floating point', () => {
    expect(parseUsdcToMicro('0')).toBe(0n)
    expect(parseUsdcToMicro('1')).toBe(1_000_000n)
    expect(parseUsdcToMicro('1.5')).toBe(1_500_000n)
    expect(parseUsdcToMicro('0.000001')).toBe(1n)
    expect(parseUsdcToMicro('10.000001')).toBe(10_000_001n)
    expect(parseUsdcToMicro('999999.999999')).toBe(999_999_999_999n)
  })

  it('rejects extra decimals, signs, exponents, and empty input', () => {
    expect(() => parseUsdcToMicro('')).toThrow()
    expect(() => parseUsdcToMicro('1.0000001')).toThrow(/6 decimal/)
    expect(() => parseUsdcToMicro('-1')).toThrow()
    expect(() => parseUsdcToMicro('1e-6')).toThrow()
    expect(() => parseUsdcToMicro('01.0')).toThrow()
    expect(() => parseUsdcToMicro('1.')).toThrow()
  })

  it('formats micro units with exact 6-decimal output', () => {
    expect(formatMicroUsdc(0n)).toBe('0.000000')
    expect(formatMicroUsdc(1n)).toBe('0.000001')
    expect(formatMicroUsdc(1_500_000n)).toBe('1.500000')
    expect(formatMicroUsdc(1_500_000n, { trim: true })).toBe('1.5')
    expect(formatMicroUsdc(1_000_000n, { trim: true })).toBe('1')
  })

  it('round-trips formatted values through the parser', () => {
    for (const micro of [0n, 1n, 42n, 1_000_000n, 123_456_789n]) {
      expect(parseUsdcToMicro(formatMicroUsdc(micro))).toBe(micro)
    }
  })

  it('parses raw micro-unit integer strings', () => {
    expect(parseMicroAmount('500000')).toBe(500_000n)
    expect(() => parseMicroAmount('1.5')).toThrow()
  })

  it('computes the 0.25% fee with a $0.10 floor and rejects amounts at or below the fee', () => {
    expect(computeBridgeFee(1_000_000n, 25n, 100_000n)).toBe(100_000n)
    expect(computeBridgeFee(1_000_000n, 25n, 0n)).toBe(2_500n)
    expect(computeBridgeFee(10_000_000n, 25n, 100_000n)).toBe(100_000n)
    expect(netAfterBridgeFee(1_000_000n, 25n, 100_000n)).toBe(900_000n)
    expect(() => netAfterBridgeFee(100_000n, 25n, 100_000n)).toThrow(/exceed/)
  })
})
