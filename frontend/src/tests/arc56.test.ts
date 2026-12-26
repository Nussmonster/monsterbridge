import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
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
  type Arc56Spec,
} from '../lib/arc56'
import { listNoArgReadonlyGetters } from '../lib/status'
import { LOCK_BOX_MBR, TRANSFER_BOX_MBR, WALLET_BUCKET_BOX_MBR } from '../lib/protocol'
import { transferBoxKey } from '../lib/boxes'

const artifactsDir = resolve(dirname(fileURLToPath(import.meta.url)), '../../../artifacts')

function loadCommittedSpec(name: string): Arc56Spec {
  return JSON.parse(readFileSync(resolve(artifactsDir, name), 'utf8')) as Arc56Spec
}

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

  it('matches the committed artifacts/*.arc56.json files on disk', () => {
    const vaultDisk = loadCommittedSpec('AlgorandUsdcVault.arc56.json')
    const voiDisk = loadCommittedSpec('VoiUsdcBridge.arc56.json')
    expect(vaultSpec.methods.map(methodSignature)).toEqual(vaultDisk.methods.map(methodSignature))
    expect(voiSpec.methods.map(methodSignature)).toEqual(voiDisk.methods.map(methodSignature))
    expect(vaultSpec.state.keys.box).toEqual(vaultDisk.state.keys.box)
    expect(voiSpec.state.keys.box).toEqual(voiDisk.state.keys.box)
  })

  it('exposes readonly getters used by the status panel', () => {
    const vaultGetters = listReadonlyGetters(vaultSpec).map((method) => method.name)
    const voiGetters = listReadonlyGetters(voiSpec).map((method) => method.name)
    for (const name of [
      'get_total_locked',
      'get_paused',
      'get_bootstrapped',
      'get_per_tx_cap',
      'get_epoch_cap',
      'get_wallet_hourly_cap',
      'get_epoch_length',
      'is_wallet_flagged',
      'get_threshold',
      'get_guardian_count',
      'get_guardian_epoch',
      'get_rotation_nonce',
      'get_transfer_ttl',
      'get_admin_nonce',
      'get_fee_bps',
      'get_min_fee',
      'get_ops_reserve_cap',
      'get_ops_reserve_balance',
      'get_voi_liquidity_surplus',
      'get_ops_treasury',
      'get_voi_liquidity_treasury',
    ]) {
      expect(vaultGetters).toContain(name)
    }
    for (const name of [
      'get_total_minted',
      'get_bridged_asset_id',
      'get_paused',
      'get_bootstrapped',
      'get_per_tx_cap',
      'get_wallet_hourly_cap',
      'get_epoch_length',
      'is_wallet_flagged',
      'get_guardian_epoch',
      'get_transfer_ttl',
      'get_admin_nonce',
      'get_fee_bps',
      'get_min_fee',
      'get_ops_reserve_cap',
      'get_ops_reserve_balance',
      'get_voi_liquidity_surplus',
    ]) {
      expect(voiGetters).toContain(name)
    }
  })

  it('keeps parameterized wallet getters out of the no-arg status scan', () => {
    expect(listNoArgReadonlyGetters(vaultSpec).map((method) => method.name)).not.toContain('is_wallet_flagged')
    expect(listNoArgReadonlyGetters(voiSpec).map((method) => method.name)).not.toContain('get_wallet_flag')
    expect(listNoArgReadonlyGetters(vaultSpec).map((method) => method.name)).not.toContain('get_ops_treasury')
    expect(listNoArgReadonlyGetters(vaultSpec).map((method) => method.name)).toContain('get_fee_bps')
    expect(getArc56Method(vaultSpec, 'is_wallet_flagged').args.map((arg) => arg.type)).toEqual(['address'])
    expect(getArc56Method(voiSpec, 'is_wallet_flagged').returns.type).toBe('bool')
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
    expect(methodSignature(getArc56Method(vaultSpec, 'refund'))).toBe(
      'refund(uint64,address,byte[],byte[])void',
    )
    expect(methodSignature(getArc56Method(voiSpec, 'refund'))).toBe('refund(uint64,address,byte[],byte[])void')
    expect(getArc56Method(vaultSpec, 'refund').args.map((arg) => arg.name)).toEqual([
      'nonce',
      'refund_to',
      'guardian_indices',
      'signatures',
    ])
    expect(methodSignature(getArc56Method(vaultSpec, 'is_wallet_flagged'))).toBe('is_wallet_flagged(address)bool')
    expect(methodSignature(getArc56Method(voiSpec, 'is_wallet_flagged'))).toBe('is_wallet_flagged(address)bool')
    expect(getAbiMethod(vaultSpec, 'lock').getSelector().length).toBe(4)
    expect(getAbiMethod(voiSpec, 'mint').getSelector().length).toBe(4)
    expect(getAbiMethod(vaultSpec, 'refund').getSelector().length).toBe(4)
  })

  it('reads named box keys from ARC-56 state', () => {
    expect(Array.from(namedBoxKey(vaultSpec, 'guardians'))).toEqual([0x47])
    expect(Array.from(namedBoxKey(voiSpec, 'pending_guardians'))).toEqual([0x50])
  })

  it('uses transfer-box plus wallet-bucket MBR for lock and burn', () => {
    expect(TRANSFER_BOX_MBR).toBe(38_100)
    expect(WALLET_BUCKET_BOX_MBR).toBe(22_100)
    expect(LOCK_BOX_MBR).toBe(60_200)
    expect(Array.from(transferBoxKey(7n))).toEqual([0x54, 0, 0, 0, 0, 0, 0, 0, 7])
  })
})
