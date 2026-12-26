import { describe, expect, it } from 'vitest'
import algosdk from 'algosdk'
import {
  encodeTransferPayload,
  inspectAttestation,
  parseAttestationJson,
  transferDigest,
  validateAttestation,
} from '../lib/attestation'
import { bytesToBase64, bytesToHex } from '../lib/bytes'

function samplePayload() {
  const recipient = algosdk.generateAccount().addr.toString()
  const srcChain = Uint8Array.from({ length: 32 }, (_, i) => i + 1)
  const dstChain = Uint8Array.from({ length: 32 }, (_, i) => 32 - i)
  return {
    src_chain: bytesToBase64(srcChain),
    dst_chain: bytesToHex(dstChain),
    src_app_id: 11,
    dst_app_id: 22,
    guardian_epoch: 3,
    nonce: 7,
    asset_id: 10458941,
    recipient,
    amount: '500000',
    deadline: 1_800_000_000,
    guardian_indices: bytesToHex(Uint8Array.of(0, 2)),
    signatures: bytesToHex(new Uint8Array(128).fill(9)),
    srcChain,
    dstChain,
    recipientAddr: recipient,
  }
}

describe('attestation JSON parser and validation', () => {
  it('parses mixed hex/base64 fields and inspects decoded values', () => {
    const sample = samplePayload()
    const parsed = parseAttestationJson(JSON.stringify(sample))
    const inspected = inspectAttestation(parsed)
    expect(parsed.srcAppId).toBe(11n)
    expect(parsed.dstAppId).toBe(22n)
    expect(parsed.guardianEpoch).toBe(3n)
    expect(parsed.amount).toBe(500_000n)
    expect(parsed.deadline).toBe(1_800_000_000n)
    expect(inspected.signatureCount).toBe(2)
    expect(inspected.guardianIndexList).toEqual([0, 2])
    expect(inspected.digest.length).toBe(32)
    expect(encodeTransferPayload(parsed).length).toBe(171)
    expect(transferDigest(parsed)).toEqual(inspected.digest)
  })

  it('rejects invalid JSON, missing fields, and bad addresses', () => {
    expect(() => parseAttestationJson('{')).toThrow(/JSON/)
    expect(() => parseAttestationJson('[]')).toThrow(/object/)
    expect(() => parseAttestationJson(JSON.stringify({ nonce: 1 }))).toThrow(/missing/)
    const sample = samplePayload()
    expect(() => parseAttestationJson(JSON.stringify({ ...sample, recipient: 'bad' }))).toThrow(/address/)
  })

  it('flags contract-expectation mismatches', () => {
    const sample = samplePayload()
    const parsed = parseAttestationJson(JSON.stringify(sample))
    const errors = validateAttestation(parsed, {
      expectedSrcAppId: 99n,
      expectedDstAppId: 22n,
      expectedAssetId: 1n,
      expectedGuardianEpoch: 4n,
      expectedSrcChain: sample.dstChain,
      expectedDstChain: sample.srcChain,
      currentTimestamp: 1_800_000_001n,
      threshold: 3n,
      guardianCount: 2n,
      perTxCap: 100n,
    })
    expect(errors.length).toBeGreaterThan(4)
    expect(errors.some((item) => item.includes('src_app_id'))).toBe(true)
    expect(errors.some((item) => item.includes('guardian_epoch'))).toBe(true)
    expect(errors.some((item) => item.includes('per_tx_cap'))).toBe(true)
    expect(errors.some((item) => item.includes('deadline'))).toBe(true)
  })

  it('rejects attestations that still use expiry_round instead of deadline', () => {
    const sample = samplePayload()
    const withoutDeadline = { ...sample, expiry_round: 9000 } as Record<string, unknown>
    delete withoutDeadline.deadline
    expect(() => parseAttestationJson(JSON.stringify(withoutDeadline))).toThrow(/deadline/)
  })

  it('rejects non-ascending guardian indices and signature length mismatches', () => {
    const sample = samplePayload()
    const parsed = parseAttestationJson(
      JSON.stringify({
        ...sample,
        guardian_indices: bytesToHex(Uint8Array.of(2, 1)),
        signatures: bytesToHex(new Uint8Array(64)),
      }),
    )
    const errors = validateAttestation(parsed)
    expect(errors.some((item) => item.includes('ascending'))).toBe(true)
    expect(errors.some((item) => item.includes('signatures length'))).toBe(true)
  })
})
