export function bytesToHex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

export function hexToBytes(hex: string): Uint8Array {
  const normalized = hex.startsWith('0x') || hex.startsWith('0X') ? hex.slice(2) : hex
  if (normalized.length % 2 !== 0) {
    throw new Error('hex string must have even length')
  }
  if (!/^[0-9a-fA-F]*$/.test(normalized)) {
    throw new Error('hex string contains invalid characters')
  }
  const out = new Uint8Array(normalized.length / 2)
  for (let i = 0; i < out.length; i += 1) {
    out[i] = Number.parseInt(normalized.slice(i * 2, i * 2 + 2), 16)
  }
  return out
}

export function bytesToBase64(bytes: Uint8Array): string {
  let binary = ''
  for (const b of bytes) binary += String.fromCharCode(b)
  return btoa(binary)
}

export function base64ToBytes(value: string): Uint8Array {
  const binary = atob(value)
  const out = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) out[i] = binary.charCodeAt(i)
  return out
}

export function decodeFlexibleBytes(value: unknown, expectedLength?: number): Uint8Array {
  if (value instanceof Uint8Array) {
    if (expectedLength !== undefined && value.length !== expectedLength) {
      throw new Error(`expected ${expectedLength} bytes, got ${value.length}`)
    }
    return value
  }
  if (Array.isArray(value) && value.every((item) => typeof item === 'number')) {
    const bytes = Uint8Array.from(value)
    if (expectedLength !== undefined && bytes.length !== expectedLength) {
      throw new Error(`expected ${expectedLength} bytes, got ${bytes.length}`)
    }
    return bytes
  }
  if (typeof value !== 'string' || value.trim() === '') {
    throw new Error('expected a hex, base64, or byte-array value')
  }
  const trimmed = value.trim()
  let bytes: Uint8Array
  if (/^(0x)?[0-9a-fA-F]+$/.test(trimmed) && trimmed.replace(/^0x/i, '').length % 2 === 0) {
    bytes = hexToBytes(trimmed)
  } else {
    try {
      bytes = base64ToBytes(trimmed)
    } catch {
      throw new Error('value is neither valid hex nor base64')
    }
  }
  if (expectedLength !== undefined && bytes.length !== expectedLength) {
    throw new Error(`expected ${expectedLength} bytes, got ${bytes.length}`)
  }
  return bytes
}

export function concatBytes(...parts: Uint8Array[]): Uint8Array {
  const total = parts.reduce((sum, part) => sum + part.length, 0)
  const out = new Uint8Array(total)
  let offset = 0
  for (const part of parts) {
    out.set(part, offset)
    offset += part.length
  }
  return out
}

export function utf8Bytes(value: string): Uint8Array {
  return new TextEncoder().encode(value)
}

export function equalBytes(a: Uint8Array, b: Uint8Array): boolean {
  if (a.length !== b.length) return false
  let diff = 0
  for (let i = 0; i < a.length; i += 1) diff |= a[i]! ^ b[i]!
  return diff === 0
}

export function u64be(value: bigint): Uint8Array {
  if (value < 0n || value > 0xffffffffffffffffn) {
    throw new Error('uint64 out of range')
  }
  const out = new Uint8Array(8)
  let remaining = value
  for (let i = 7; i >= 0; i -= 1) {
    out[i] = Number(remaining & 0xffn)
    remaining >>= 8n
  }
  return out
}

export function asBigInt(value: unknown, field: string): bigint {
  if (typeof value === 'bigint') return value
  if (typeof value === 'number') {
    if (!Number.isInteger(value) || !Number.isSafeInteger(value)) {
      throw new Error(`${field} must be an integer`)
    }
    return BigInt(value)
  }
  if (typeof value === 'string' && /^(0|[1-9][0-9]*)$/.test(value.trim())) {
    return BigInt(value.trim())
  }
  throw new Error(`${field} must be an unsigned integer`)
}

export function asSafeNumber(value: bigint, field: string): number {
  if (value < 0n || value > BigInt(Number.MAX_SAFE_INTEGER)) {
    throw new Error(`${field} exceeds JavaScript safe integer range`)
  }
  return Number(value)
}
