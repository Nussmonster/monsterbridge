import { describe, expect, it } from 'vitest'
import algosdk from 'algosdk'
import { getArc56Method, methodSignature, vaultSpec, voiSpec } from '../lib/arc56'
import { decodeTransferRecord, parseRefundAttestationJson, refundDigest } from '../lib/refund'
import { bytesToHex } from '../lib/bytes'
import { TRANSFER_RECORD_LENGTH } from '../lib/protocol'

describe('refund attestation and transfer records', () => {
  it('exposes refund(uint64,byte[],byte[])void on both ARC-56 specs', () => {
    expect(methodSignature(getArc56Method(vaultSpec, 'refund'))).toBe('refund(uint64,byte[],byte[])void')
    expect(methodSignature(getArc56Method(voiSpec, 'refund'))).toBe('refund(uint64,byte[],byte[])void')
  })

  it('decodes an 80-byte transfer record', () => {
    const sender = algosdk.generateAccount().addr
    const recipient = algosdk.generateAccount().addr
    const raw = new Uint8Array(TRANSFER_RECORD_LENGTH)
    raw.set(algosdk.decodeAddress(sender.toString()).publicKey, 0)
    raw.set(algosdk.decodeAddress(recipient.toString()).publicKey, 32)
    raw[71] = 5
    raw[79] = 9
    const decoded = decodeTransferRecord(raw)
    expect(decoded.sender).toBe(sender.toString())
    expect(decoded.recipient).toBe(recipient.toString())
    expect(decoded.amount).toBe(5n)
    expect(decoded.deadline).toBe(9n)
  })

  it('parses a refund attestation and rejects bad signature lengths', () => {
    const parsed = parseRefundAttestationJson(
      JSON.stringify({
        nonce: 4,
        guardian_indices: bytesToHex(Uint8Array.of(0, 2)),
        signatures: bytesToHex(new Uint8Array(128).fill(1)),
      }),
    )
    expect(parsed.nonce).toBe(4n)
    expect(() =>
      parseRefundAttestationJson(
        JSON.stringify({
          nonce: 4,
          guardian_indices: bytesToHex(Uint8Array.of(0, 2)),
          signatures: bytesToHex(new Uint8Array(64)),
        }),
      ),
    ).toThrow(/signatures length/)
  })

  it('builds a 32-byte refund digest from the source genesis, app, epoch, nonce, and record', () => {
    const digest = refundDigest({
      genesisHash: new Uint8Array(32).fill(3),
      appId: 11n,
      guardianEpoch: 2n,
      nonce: 4n,
      record: new Uint8Array(TRANSFER_RECORD_LENGTH).fill(7),
    })
    expect(digest.length).toBe(32)
  })
})
