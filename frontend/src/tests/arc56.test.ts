import { describe, expect, it } from 'vitest'
import {
  getAbiMethod,
  getArc56Method,
  listMethodNames,
  listReadonlyGetters,
  methodSignature,
  namedBoxKey,
  vaultSpec,
  voiSpec,
} from '../lib/arc56'
import { TRANSFER_BOX_MBR } from '../lib/protocol'
import { transferBoxKey } from '../lib/boxes'

describe('committed ARC-56 specs', () => {
  it('loads both specs and exposes the user-facing methods', () => {
    expect(vaultSpec.name).toBe('AlgorandUsdcVault')
    expect(voiSpec.name).toBe('VoiUsdcBridge')
    for (const name of ['lock', 'release', 'refund']) {
      expect(listMethodNames(vaultSpec)).toContain(name)
    }
    for (const name of ['mint', 'burn', 'refund']) {
      expect(listMethodNames(voiSpec)).toContain(name)
    }
  })

  it('exposes readonly getters used by the status panel', () => {
    const vaultGetters = listReadonlyGetters(vaultSpec).map((method) => method.name)
    const voiGetters = listReadonlyGetters(voiSpec).map((method) => method.name)
    for (const name of [
      'get_total_locked',
      'get_paused',
      'get_bootstrapped',
      'get_per_tx_cap',
      'get_threshold',
      'get_guardian_count',
      'get_guardian_epoch',
      'get_rotation_nonce',
      'get_transfer_ttl',
      'get_admin_nonce',
    ]) {
      expect(vaultGetters).toContain(name)
    }
    for (const name of [
      'get_total_minted',
      'get_bridged_asset_id',
      'get_paused',
      'get_bootstrapped',
      'get_per_tx_cap',
      'get_guardian_epoch',
      'get_transfer_ttl',
      'get_admin_nonce',
    ]) {
      expect(voiGetters).toContain(name)
    }
  })

  it('derives ABI selectors from the committed method signatures', () => {
    expect(methodSignature(getArc56Method(vaultSpec, 'lock'))).toBe('lock(pay,axfer,address)uint64')
    expect(methodSignature(getArc56Method(vaultSpec, 'release'))).toBe(
      'release(pay,uint64,uint64,address,uint64,uint64,byte[],byte[])void',
    )
    expect(getArc56Method(vaultSpec, 'release').args.map((arg) => arg.name)).toContain('deadline')
    expect(methodSignature(getArc56Method(voiSpec, 'mint'))).toBe(
      'mint(pay,uint64,uint64,address,uint64,uint64,byte[],byte[])void',
    )
    expect(getArc56Method(voiSpec, 'mint').args.map((arg) => arg.name)).toContain('deadline')
    expect(methodSignature(getArc56Method(voiSpec, 'burn'))).toBe('burn(pay,axfer,address)uint64')
    expect(getArc56Method(vaultSpec, 'lock').args.map((arg) => arg.name)).toEqual([
      'mbr_payment',
      'deposit',
      'voi_recipient',
    ])
    expect(getArc56Method(voiSpec, 'burn').args.map((arg) => arg.name)).toEqual([
      'mbr_payment',
      'deposit',
      'algorand_recipient',
    ])
    expect(methodSignature(getArc56Method(vaultSpec, 'refund'))).toBe('refund(uint64,byte[],byte[])void')
    expect(getAbiMethod(vaultSpec, 'lock').getSelector().length).toBe(4)
    expect(getAbiMethod(voiSpec, 'mint').getSelector().length).toBe(4)
  })

  it('reads named box keys from ARC-56 state', () => {
    expect(Array.from(namedBoxKey(vaultSpec, 'guardians'))).toEqual([0x47])
    expect(Array.from(namedBoxKey(voiSpec, 'pending_guardians'))).toEqual([0x50])
  })

  it('uses the PR #2 transfer-box MBR of 0.0381 ALGO/VOI', () => {
    expect(TRANSFER_BOX_MBR).toBe(38_100)
    expect(Array.from(transferBoxKey(7n))).toEqual([0x54, 0, 0, 0, 0, 0, 0, 0, 7])
  })
})
