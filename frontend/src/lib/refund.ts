import algosdk from 'algosdk'
import { sha512_256 } from '@noble/hashes/sha2.js'
import { asBigInt, concatBytes, decodeFlexibleBytes, u64be, utf8Bytes } from './bytes'
import { isValidAvmAddress } from './address'
import {
  MSG_REFUND,
  PROTOCOL_TAG,
  PROTOCOL_VERSION,
  TRANSFER_RECORD_LENGTH,
  UINT64_MAX,
  ZERO_ADDRESS,
} from './protocol'

export type TransferRecord = {
  sender: string
  recipient: string
  amount: bigint
  deadline: bigint
  raw: Uint8Array
}

export type RefundAttestation = {
  nonce: bigint
  refundTo: string | null
  guardianIndices: Uint8Array
  signatures: Uint8Array
}

export type RefundReadinessInput = {
  deadline: bigint
  currentTimestamp: bigint
  paused: boolean
  bootstrapped: boolean
  senderFlagged: boolean
  recipientFlagged: boolean
  activeWalletFlagged: boolean
}

function asUint64(value: unknown, field: string): bigint {
  const parsed = asBigInt(value, field)
  if (parsed < 0n || parsed > UINT64_MAX) throw new Error(`${field} is outside uint64 range`)
  return parsed
}

function optionalAddress(value: unknown, field: string): string | null {
  if (value === undefined || value === null || value === '') return null
  if (typeof value !== 'string') throw new Error(`${field} must be a string address`)
  const trimmed = value.trim()
  if (trimmed === '') return null
  if (!isValidAvmAddress(trimmed)) throw new Error(`${field} is not a valid Algorand/Voi address`)
  return trimmed
}

/** Pay the original sender unless guardians attested a fallback address. */
export function resolveRefundRecipient(sender: string, refundTo?: string | null): string {
  if (!refundTo || refundTo === ZERO_ADDRESS || refundTo === sender) return sender
  return refundTo
}

export function decodeTransferRecord(raw: Uint8Array): TransferRecord {
  if (raw.length !== TRANSFER_RECORD_LENGTH) {
    throw new Error(`transfer record must be ${TRANSFER_RECORD_LENGTH} bytes`)
  }
  const sender = algosdk.encodeAddress(raw.slice(0, 32))
  const recipient = algosdk.encodeAddress(raw.slice(32, 64))
  const amount = raw.slice(64, 72).reduce((value, byte) => (value << 8n) + BigInt(byte), 0n)
  const deadline = raw.slice(72, 80).reduce((value, byte) => (value << 8n) + BigInt(byte), 0n)
  return { sender, recipient, amount, deadline, raw }
}

export function parseRefundAttestationJson(raw: string): RefundAttestation {
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    throw new Error('refund attestation is not valid JSON')
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('refund attestation JSON must be an object')
  }
  const record = parsed as Record<string, unknown>
  if (record.nonce === undefined) throw new Error('refund attestation is missing nonce')
  const indices = record.guardian_indices ?? record.guardianIndices ?? record.indices
  const signatures = record.signatures
  if (indices === undefined) throw new Error('refund attestation is missing guardian_indices')
  if (signatures === undefined) throw new Error('refund attestation is missing signatures')
  const guardianIndices = decodeFlexibleBytes(indices)
  const signatureBytes = decodeFlexibleBytes(signatures)
  if (guardianIndices.length === 0) throw new Error('guardian_indices is empty')
  if (signatureBytes.length !== guardianIndices.length * 64) {
    throw new Error('signatures length must equal guardian count × 64')
  }
  for (let i = 1; i < guardianIndices.length; i += 1) {
    if (guardianIndices[i]! <= guardianIndices[i - 1]!) {
      throw new Error('guardian indices must be strictly ascending')
    }
  }
  return {
    nonce: asUint64(record.nonce, 'nonce'),
    refundTo: optionalAddress(record.refund_to ?? record.refundTo, 'refund_to'),
    guardianIndices,
    signatures: signatureBytes,
  }
}

export function refundDigest(args: {
  genesisHash: Uint8Array
  appId: bigint
  guardianEpoch: bigint
  nonce: bigint
  record: Uint8Array
  refundTo: string
}): Uint8Array {
  if (args.genesisHash.length !== 32) throw new Error('genesis hash must be 32 bytes')
  if (args.record.length !== TRANSFER_RECORD_LENGTH) {
    throw new Error(`transfer record must be ${TRANSFER_RECORD_LENGTH} bytes`)
  }
  if (!isValidAvmAddress(args.refundTo)) {
    throw new Error('refund_to must be a valid Algorand/Voi address')
  }
  return sha512_256(
    concatBytes(
      utf8Bytes(PROTOCOL_TAG),
      Uint8Array.of(PROTOCOL_VERSION),
      u64be(MSG_REFUND),
      args.genesisHash,
      u64be(args.appId),
      u64be(args.guardianEpoch),
      u64be(args.nonce),
      args.record,
      algosdk.decodeAddress(args.refundTo).publicKey,
    ),
  )
}

/**
 * Refunds stay available while paused. They still require bootstrap, an expired
 * deadline, and unflagged sender / payout / connected wallets.
 */
export function validateRefundReadiness(input: RefundReadinessInput): string[] {
  const errors: string[] = []
  if (input.currentTimestamp <= input.deadline) {
    errors.push('transfer deadline has not passed; refund is not yet available')
  }
  if (!input.bootstrapped) {
    errors.push('source contract is not bootstrapped')
  }
  if (input.activeWalletFlagged) {
    errors.push('connected wallet is flagged and cannot submit lock, burn, claim, or refund')
  }
  if (input.senderFlagged) {
    errors.push('original sender is flagged and cannot receive or authorize a refund')
  }
  if (input.recipientFlagged) {
    errors.push('refund payout wallet is flagged')
  }
  return errors
}
