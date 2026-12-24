import algosdk from 'algosdk'
import { sha512_256 } from '@noble/hashes/sha2.js'
import { asBigInt, decodeFlexibleBytes, equalBytes, u64be, utf8Bytes, concatBytes } from './bytes'
import { validateRecipient } from './address'
import { MSG_TRANSFER, PROTOCOL_TAG, PROTOCOL_VERSION, UINT64_MAX } from './protocol'

export type AttestationPayload = {
  srcChain: Uint8Array
  dstChain: Uint8Array
  srcAppId: bigint
  dstAppId: bigint
  guardianEpoch: bigint
  nonce: bigint
  assetId: bigint
  recipient: string
  amount: bigint
  expiryRound: bigint
  guardianIndices: Uint8Array
  signatures: Uint8Array
}

export type AttestationInspection = AttestationPayload & {
  digest: Uint8Array
  signatureCount: number
  guardianIndexList: number[]
}

export type AttestationValidationContext = {
  expectedSrcAppId?: bigint
  expectedDstAppId?: bigint
  expectedAssetId?: bigint
  expectedGuardianEpoch?: bigint
  expectedSrcChain?: Uint8Array
  expectedDstChain?: Uint8Array
  currentRound?: bigint
  threshold?: bigint
  guardianCount?: bigint
  perTxCap?: bigint
}

const FIELD_ALIASES: Record<string, string[]> = {
  src_chain: ['src_chain', 'srcChain', 'source_chain', 'sourceChain'],
  dst_chain: ['dst_chain', 'dstChain', 'dest_chain', 'destChain', 'destination_chain'],
  src_app_id: ['src_app_id', 'srcAppId', 'source_app_id', 'sourceAppId'],
  dst_app_id: ['dst_app_id', 'dstAppId', 'dest_app_id', 'destAppId', 'destination_app_id'],
  guardian_epoch: ['guardian_epoch', 'guardianEpoch'],
  nonce: ['nonce'],
  asset_id: ['asset_id', 'assetId'],
  recipient: ['recipient'],
  amount: ['amount'],
  expiry_round: ['expiry_round', 'expiryRound'],
  guardian_indices: ['guardian_indices', 'guardianIndices', 'indices'],
  signatures: ['signatures'],
}

function pick(record: Record<string, unknown>, field: string): unknown {
  for (const alias of FIELD_ALIASES[field] ?? [field]) {
    if (alias in record) return record[alias]
  }
  return undefined
}

function requireField(record: Record<string, unknown>, field: string): unknown {
  const value = pick(record, field)
  if (value === undefined || value === null || value === '') {
    throw new Error(`attestation is missing ${field}`)
  }
  return value
}

function asUint64(value: unknown, field: string): bigint {
  const parsed = asBigInt(value, field)
  if (parsed < 0n || parsed > UINT64_MAX) {
    throw new Error(`${field} is outside uint64 range`)
  }
  return parsed
}

export function encodeTransferPayload(payload: Omit<AttestationPayload, 'guardianIndices' | 'signatures'>): Uint8Array {
  const recipient = validateRecipient(payload.recipient)
  if (!recipient.ok) throw new Error(recipient.error)
  return concatBytes(
    utf8Bytes(PROTOCOL_TAG),
    Uint8Array.of(PROTOCOL_VERSION),
    u64be(MSG_TRANSFER),
    u64be(payload.guardianEpoch),
    payload.srcChain,
    payload.dstChain,
    u64be(payload.srcAppId),
    u64be(payload.dstAppId),
    u64be(payload.nonce),
    u64be(payload.assetId),
    algosdk.decodeAddress(recipient.address).publicKey,
    u64be(payload.amount),
    u64be(payload.expiryRound),
  )
}

export function transferDigest(payload: Omit<AttestationPayload, 'guardianIndices' | 'signatures'>): Uint8Array {
  return sha512_256(encodeTransferPayload(payload))
}

export function parseAttestationJson(raw: string): AttestationPayload {
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    throw new Error('attestation is not valid JSON')
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('attestation JSON must be an object')
  }
  const record = parsed as Record<string, unknown>
  const recipientRaw = requireField(record, 'recipient')
  if (typeof recipientRaw !== 'string') {
    throw new Error('recipient must be a string address')
  }
  const recipient = validateRecipient(recipientRaw)
  if (!recipient.ok) throw new Error(recipient.error)

  return {
    srcChain: decodeFlexibleBytes(requireField(record, 'src_chain'), 32),
    dstChain: decodeFlexibleBytes(requireField(record, 'dst_chain'), 32),
    srcAppId: asUint64(requireField(record, 'src_app_id'), 'src_app_id'),
    dstAppId: asUint64(requireField(record, 'dst_app_id'), 'dst_app_id'),
    guardianEpoch: asUint64(requireField(record, 'guardian_epoch'), 'guardian_epoch'),
    nonce: asUint64(requireField(record, 'nonce'), 'nonce'),
    assetId: asUint64(requireField(record, 'asset_id'), 'asset_id'),
    recipient: recipient.address,
    amount: asUint64(requireField(record, 'amount'), 'amount'),
    expiryRound: asUint64(requireField(record, 'expiry_round'), 'expiry_round'),
    guardianIndices: decodeFlexibleBytes(requireField(record, 'guardian_indices')),
    signatures: decodeFlexibleBytes(requireField(record, 'signatures')),
  }
}

export function inspectAttestation(payload: AttestationPayload): AttestationInspection {
  return {
    ...payload,
    digest: transferDigest(payload),
    signatureCount: payload.guardianIndices.length,
    guardianIndexList: Array.from(payload.guardianIndices),
  }
}

export function validateAttestation(
  payload: AttestationPayload,
  context: AttestationValidationContext = {},
): string[] {
  const errors: string[] = []
  if (payload.srcChain.length !== 32 || payload.dstChain.length !== 32) {
    errors.push('source and destination genesis hashes must be 32 bytes')
  }
  if (equalBytes(payload.srcChain, payload.dstChain)) {
    errors.push('source and destination genesis hashes must differ')
  }
  if (payload.amount <= 0n) errors.push('amount must be greater than zero')
  if (payload.srcAppId <= 0n || payload.dstAppId <= 0n) {
    errors.push('source and destination app ids must be non-zero')
  }
  const indices = Array.from(payload.guardianIndices)
  if (indices.length === 0) errors.push('guardian_indices is empty')
  for (let i = 1; i < indices.length; i += 1) {
    if (indices[i]! <= indices[i - 1]!) {
      errors.push('guardian indices must be strictly ascending')
      break
    }
  }
  if (payload.signatures.length !== indices.length * 64) {
    errors.push('signatures length must equal guardian count × 64')
  }
  if (context.expectedSrcAppId !== undefined && payload.srcAppId !== context.expectedSrcAppId) {
    errors.push('src_app_id does not match the configured peer app')
  }
  if (context.expectedDstAppId !== undefined && payload.dstAppId !== context.expectedDstAppId) {
    errors.push('dst_app_id does not match the destination app')
  }
  if (context.expectedAssetId !== undefined && payload.assetId !== context.expectedAssetId) {
    errors.push('asset_id does not match the Algorand USDC asset bound by the contracts')
  }
  if (context.expectedGuardianEpoch !== undefined && payload.guardianEpoch !== context.expectedGuardianEpoch) {
    errors.push('guardian_epoch does not match the destination contract epoch')
  }
  if (context.expectedSrcChain && !equalBytes(payload.srcChain, context.expectedSrcChain)) {
    errors.push('src_chain does not match the live source genesis hash')
  }
  if (context.expectedDstChain && !equalBytes(payload.dstChain, context.expectedDstChain)) {
    errors.push('dst_chain does not match the live destination genesis hash')
  }
  if (context.currentRound !== undefined && payload.expiryRound < context.currentRound) {
    errors.push('attestation expiry_round is already in the past')
  }
  if (context.threshold !== undefined && BigInt(indices.length) < context.threshold) {
    errors.push('signature count is below the on-chain threshold')
  }
  if (context.guardianCount !== undefined) {
    if (BigInt(indices.length) > context.guardianCount) {
      errors.push('signature count exceeds guardian_count')
    }
    if (indices.some((index) => BigInt(index) >= context.guardianCount!)) {
      errors.push('guardian index is out of range for guardian_count')
    }
  }
  if (context.perTxCap !== undefined && payload.amount > context.perTxCap) {
    errors.push('amount exceeds destination per_tx_cap')
  }
  return errors
}
