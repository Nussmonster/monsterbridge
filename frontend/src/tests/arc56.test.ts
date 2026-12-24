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

describe('committed ARC-56 specs', () => {
  it('loads both specs and exposes the user-facing methods', () => {
    expect(vaultSpec.name).toBe('AlgorandUsdcVault')
    expect(voiSpec.name).toBe('VoiUsdcBridge')
    for (const name of ['lock', 'release']) {
      expect(listMethodNames(vaultSpec)).toContain(name)
    }
    for (const name of ['mint', 'burn']) {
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
    ]) {
      expect(voiGetters).toContain(name)
    }
  })

  it('derives ABI selectors from the committed method signatures', () => {
    expect(methodSignature(getArc56Method(vaultSpec, 'lock'))).toBe('lock(axfer,address)uint64')
    expect(methodSignature(getArc56Method(vaultSpec, 'release'))).toBe(
      'release(pay,uint64,uint64,address,uint64,uint64,byte[],byte[])void',
    )
    expect(methodSignature(getArc56Method(voiSpec, 'mint'))).toBe(
      'mint(pay,uint64,uint64,address,uint64,uint64,byte[],byte[])void',
    )
    expect(methodSignature(getArc56Method(voiSpec, 'burn'))).toBe('burn(axfer,address)uint64')
    expect(getAbiMethod(vaultSpec, 'lock').getSelector().length).toBe(4)
    expect(getAbiMethod(voiSpec, 'mint').getSelector().length).toBe(4)
  })

  it('reads named box keys from ARC-56 state', () => {
    expect(Array.from(namedBoxKey(vaultSpec, 'guardians'))).toEqual([0x47])
    expect(Array.from(namedBoxKey(voiSpec, 'pending_guardians'))).toEqual([0x50])
  })
})
