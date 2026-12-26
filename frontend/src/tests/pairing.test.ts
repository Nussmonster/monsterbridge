import { describe, expect, it } from 'vitest'
import { checkPairedApps, type ContractStatus } from '../lib/status'

function status(partial: Partial<ContractStatus> & { appId: number; specName: string }): ContractStatus {
  return {
    getters: {},
    globals: {},
    getterSource: 'global-state',
    ...partial,
  }
}

const algoGenesis = Uint8Array.from({ length: 32 }, (_, i) => i + 1)
const voiGenesis = Uint8Array.from({ length: 32 }, (_, i) => 100 + i)

describe('paired vault and bridge checks', () => {
  it('accepts apps that point at each other with matching genesis and USDC ids', () => {
    const result = checkPairedApps({
      vaultAppId: 11,
      voiAppId: 22,
      configuredUsdcAssetId: 10458941n,
      vault: status({
        appId: 11,
        specName: 'AlgorandUsdcVault',
        getters: { get_peer_app_id: 22n },
        globals: {
          peer_app_id: 22n,
          local_genesis: algoGenesis,
          peer_genesis: voiGenesis,
          usdc_asset_id: 10458941n,
        },
      }),
      voi: status({
        appId: 22,
        specName: 'VoiUsdcBridge',
        getters: { get_peer_app_id: 11n },
        globals: {
          peer_app_id: 11n,
          local_genesis: voiGenesis,
          peer_genesis: algoGenesis,
          peer_usdc_asset_id: 10458941n,
        },
      }),
    })
    expect(result).toEqual({ ok: true })
  })

  it('rejects mismatched peer app ids, genesis hashes, and USDC asset ids', () => {
    const result = checkPairedApps({
      vaultAppId: 11,
      voiAppId: 22,
      configuredUsdcAssetId: 10458941n,
      vault: status({
        appId: 11,
        specName: 'AlgorandUsdcVault',
        getters: { get_peer_app_id: 99n },
        globals: {
          peer_app_id: 99n,
          local_genesis: algoGenesis,
          peer_genesis: algoGenesis,
          usdc_asset_id: 1n,
        },
      }),
      voi: status({
        appId: 22,
        specName: 'VoiUsdcBridge',
        getters: { get_peer_app_id: 11n },
        globals: {
          peer_app_id: 11n,
          local_genesis: voiGenesis,
          peer_genesis: algoGenesis,
          peer_usdc_asset_id: 2n,
        },
      }),
    })
    expect(result.ok).toBe(false)
    if (!result.ok) {
      expect(result.mismatches.some((item) => item.includes('peer_app_id'))).toBe(true)
      expect(result.mismatches.some((item) => item.includes('genesis'))).toBe(true)
      expect(result.mismatches.some((item) => item.includes('USDC'))).toBe(true)
    }
  })
})
