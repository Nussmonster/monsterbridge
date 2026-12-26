import { describe, expect, it } from 'vitest'
import algosdk from 'algosdk'
import { sha512_256 } from '@noble/hashes/sha2.js'
import { getArc56Method, methodSignature, vaultSpec, voiSpec } from '../lib/arc56'
import {
  decodeTransferRecord,
  parseRefundAttestationJson,
  refundDigest,
  resolveRefundRecipient,
  validateRefundReadiness,
} from '../lib/refund'
import { refundBoxRefs } from '../lib/boxes'
import { bytesToHex, concatBytes, u64be, utf8Bytes } from '../lib/bytes'
import { MSG_REFUND, PROTOCOL_TAG, PROTOCOL_VERSION, TRANSFER_RECORD_LENGTH, ZERO_ADDRESS } from '../lib/protocol'

function sampleRecord() {
  const sender = algosdk.generateAccount().addr.toString()
  const recipient = algosdk.generateAccount().addr.toString()
  const raw = new Uint8Array(TRANSFER_RECORD_LENGTH)
  raw.set(algosdk.decodeAddress(sender).publicKey, 0)
  raw.set(algosdk.decodeAddress(recipient).publicKey, 32)
  raw[71] = 5
  raw[79] = 9
  return { sender, recipient, raw }
}

describe('refund attestation and transfer records', () => {
  it('exposes refund(uint64,address,byte[],byte[])void on both ARC-56 specs', () => {
    expect(methodSignature(getArc56Method(vaultSpec, 'refund'))).toBe('refund(uint64,address,byte[],byte[])void')
    expect(methodSignature(getArc56Method(voiSpec, 'refund'))).toBe('refund(uint64,address,byte[],byte[])void')
  })

  it('decodes an 80-byte transfer record', () => {
    const sample = sampleRecord()
    const decoded = decodeTransferRecord(sample.raw)
    expect(decoded.sender).toBe(sample.sender)
    expect(decoded.recipient).toBe(sample.recipient)
    expect(decoded.amount).toBe(5n)
    expect(decoded.deadline).toBe(9n)
  })

  it('parses a refund attestation including optional refund_to', () => {
    const fallback = algosdk.generateAccount().addr.toString()
    const parsed = parseRefundAttestationJson(
      JSON.stringify({
        nonce: 4,
        refund_to: fallback,
        guardian_indices: bytesToHex(Uint8Array.of(0, 2)),
        signatures: bytesToHex(new Uint8Array(128).fill(1)),
      }),
    )
    expect(parsed.nonce).toBe(4n)
    expect(parsed.refundTo).toBe(fallback)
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

  it('defaults refund_to to the original sender when omitted, zero, or equal to sender', () => {
    const sender = algosdk.generateAccount().addr.toString()
    const fallback = algosdk.generateAccount().addr.toString()
    expect(resolveRefundRecipient(sender, null)).toBe(sender)
    expect(resolveRefundRecipient(sender, ZERO_ADDRESS)).toBe(sender)
    expect(resolveRefundRecipient(sender, sender)).toBe(sender)
    expect(resolveRefundRecipient(sender, fallback)).toBe(fallback)
  })

  it('builds a refund digest that binds nonce, record, and resolved refund_to', () => {
    const sample = sampleRecord()
    const genesisHash = new Uint8Array(32).fill(3)
    const digest = refundDigest({
      genesisHash,
      appId: 11n,
      guardianEpoch: 2n,
      nonce: 4n,
      record: sample.raw,
      refundTo: sample.sender,
    })
    const expected = sha512_256(
      concatBytes(
        utf8Bytes(PROTOCOL_TAG),
        Uint8Array.of(PROTOCOL_VERSION),
        u64be(MSG_REFUND),
        genesisHash,
        u64be(11n),
        u64be(2n),
        u64be(4n),
        sample.raw,
        algosdk.decodeAddress(sample.sender).publicKey,
      ),
    )
    expect(digest).toEqual(expected)
    const fallbackDigest = refundDigest({
      genesisHash,
      appId: 11n,
      guardianEpoch: 2n,
      nonce: 4n,
      record: sample.raw,
      refundTo: sample.recipient,
    })
    expect(fallbackDigest).not.toEqual(digest)
  })

  it('references guardian, transfer, wallet-bucket, and flag boxes for refunds', () => {
    const sample = sampleRecord()
    const boxes = refundBoxRefs(vaultSpec, 11, 4n, sample.sender, sample.sender)
    const names = boxes.map((box) => Array.from(box.name as Uint8Array))
    expect(names[0]).toEqual([0x47])
    expect(names[1]).toEqual([0x54, 0, 0, 0, 0, 0, 0, 0, 4])
    expect(names.some((name) => name[0] === 0x57)).toBe(true)
    expect(names.some((name) => name[0] === 0x46)).toBe(true)
    const fallbackBoxes = refundBoxRefs(vaultSpec, 11, 4n, sample.sender, sample.recipient)
    expect(fallbackBoxes.length).toBeGreaterThan(boxes.length)
  })

  it('keeps refunds available while paused and still requires bootstrap and unflagged wallets', () => {
    expect(
      validateRefundReadiness({
        deadline: 10n,
        currentTimestamp: 11n,
        paused: true,
        bootstrapped: true,
        senderFlagged: false,
        recipientFlagged: false,
        activeWalletFlagged: false,
      }),
    ).toEqual([])
    expect(
      validateRefundReadiness({
        deadline: 10n,
        currentTimestamp: 11n,
        paused: true,
        bootstrapped: false,
        senderFlagged: false,
        recipientFlagged: false,
        activeWalletFlagged: false,
      }).some((item) => item.includes('bootstrapped')),
    ).toBe(true)
    expect(
      validateRefundReadiness({
        deadline: 10n,
        currentTimestamp: 11n,
        paused: false,
        bootstrapped: true,
        senderFlagged: false,
        recipientFlagged: false,
        activeWalletFlagged: true,
      }).some((item) => item.includes('flagged')),
    ).toBe(true)
  })
})
