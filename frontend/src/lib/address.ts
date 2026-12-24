import algosdk from 'algosdk'
import { ZERO_ADDRESS } from './protocol'

export function isValidAvmAddress(address: string): boolean {
  return algosdk.isValidAddress(address.trim())
}

export function validateRecipient(address: string): { ok: true; address: string } | { ok: false; error: string } {
  const trimmed = address.trim()
  if (trimmed === '') return { ok: false, error: 'recipient address is required' }
  if (!algosdk.isValidAddress(trimmed)) {
    return { ok: false, error: 'recipient is not a valid Algorand/Voi address' }
  }
  if (trimmed === ZERO_ADDRESS) {
    return { ok: false, error: 'recipient cannot be the zero address' }
  }
  return { ok: true, address: trimmed }
}

export function shortenAddress(address: string, size = 6): string {
  if (address.length <= size * 2) return address
  return `${address.slice(0, size)}…${address.slice(-size)}`
}
