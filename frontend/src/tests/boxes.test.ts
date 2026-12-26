import { describe, expect, it } from 'vitest'
import algosdk from 'algosdk'
import { flagBoxKey, lockBoxRefs, walletBucketBoxKey } from '../lib/boxes'
import { CLAIM_WITH_WALLET_MBR, LOCK_BOX_MBR } from '../lib/protocol'

describe('wallet bucket and flag box references', () => {
  it('builds W and F box names from the wallet public key', () => {
    const address = algosdk.generateAccount().addr.toString()
    const pubkey = algosdk.decodeAddress(address).publicKey
    expect(Array.from(walletBucketBoxKey(address).slice(0, 1))).toEqual([0x57])
    expect(Array.from(flagBoxKey(address).slice(0, 1))).toEqual([0x46])
    expect(Array.from(walletBucketBoxKey(address).slice(1))).toEqual(Array.from(pubkey))
    expect(Array.from(flagBoxKey(address).slice(1))).toEqual(Array.from(pubkey))
  })

  it('includes sender and recipient wallet boxes on lock when they differ', () => {
    const sender = algosdk.generateAccount().addr.toString()
    const recipient = algosdk.generateAccount().addr.toString()
    const same = lockBoxRefs(7, 1n, sender, sender)
    const different = lockBoxRefs(7, 1n, sender, recipient)
    expect(same.length).toBe(3)
    expect(different.length).toBe(5)
    expect(LOCK_BOX_MBR).toBe(60_200)
    expect(CLAIM_WITH_WALLET_MBR).toBe(47_900)
  })
})
