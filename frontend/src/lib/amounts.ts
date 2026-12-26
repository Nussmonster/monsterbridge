import { UINT64_MAX, USDC_DECIMALS, USDC_SCALE } from './protocol'

export class AmountParseError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'AmountParseError'
  }
}

/**
 * Parse a human USDC amount into 6-decimal micro-units using BigInt only.
 * Accepts "1", "1.5", "0.000001". Rejects extra decimals, signs, and exponents.
 */
export function parseUsdcToMicro(input: string): bigint {
  const raw = input.trim()
  if (raw === '') throw new AmountParseError('amount is required')
  if (!/^(0|[1-9][0-9]*)(\.[0-9]+)?$/.test(raw)) {
    throw new AmountParseError('amount must be a non-negative decimal with up to 6 places')
  }
  const [wholePart, fracPart = ''] = raw.split('.')
  if (fracPart.length > USDC_DECIMALS) {
    throw new AmountParseError('USDC supports at most 6 decimal places')
  }
  const paddedFrac = fracPart.padEnd(USDC_DECIMALS, '0')
  const micro = BigInt(wholePart ?? '0') * USDC_SCALE + BigInt(paddedFrac || '0')
  if (micro > UINT64_MAX) {
    throw new AmountParseError('amount exceeds uint64 micro-USDC range')
  }
  return micro
}

export function formatMicroUsdc(micro: bigint, options?: { trim?: boolean }): string {
  if (micro < 0n) throw new AmountParseError('amount cannot be negative')
  const whole = micro / USDC_SCALE
  const frac = micro % USDC_SCALE
  const fracStr = frac.toString().padStart(USDC_DECIMALS, '0')
  if (options?.trim) {
    const trimmed = fracStr.replace(/0+$/, '')
    return trimmed.length === 0 ? whole.toString() : `${whole.toString()}.${trimmed}`
  }
  return `${whole.toString()}.${fracStr}`
}

export function parseMicroAmount(input: string): bigint {
  const raw = input.trim()
  if (!/^(0|[1-9][0-9]*)$/.test(raw)) {
    throw new AmountParseError('micro amount must be an unsigned integer string')
  }
  const value = BigInt(raw)
  if (value > UINT64_MAX) {
    throw new AmountParseError('amount exceeds uint64 micro-USDC range')
  }
  return value
}

/** Matches smart_contracts/common.py compute_bridge_fee. */
export function computeBridgeFee(gross: bigint, feeBps: bigint, minFee: bigint): bigint {
  if (gross < 0n || feeBps < 0n || minFee < 0n) {
    throw new AmountParseError('fee inputs cannot be negative')
  }
  const pct = (gross * feeBps + 9_999n) / 10_000n
  return pct > minFee ? pct : minFee
}

export function netAfterBridgeFee(gross: bigint, feeBps: bigint, minFee: bigint): bigint {
  const fee = computeBridgeFee(gross, feeBps, minFee)
  if (gross <= fee) {
    throw new AmountParseError('amount must exceed bridge fee')
  }
  return gross - fee
}
