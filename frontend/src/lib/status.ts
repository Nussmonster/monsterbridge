import algosdk from 'algosdk'
import {
  decodeGlobalState,
  getAbiMethod,
  listReadonlyGetters,
  vaultSpec,
  voiSpec,
  type Arc56Spec,
} from './arc56'
import { ZERO_ADDRESS } from './protocol'

export type ContractStatus = {
  appId: number
  specName: string
  getters: Record<string, bigint>
  globals: Record<string, bigint | Uint8Array | string>
  getterSource: 'arc56-readonly' | 'global-state'
  error?: string
}

const simulateSigner: algosdk.TransactionSigner = async () => []

export async function readReadonlyGetters(
  client: algosdk.Algodv2,
  spec: Arc56Spec,
  appId: number,
): Promise<Record<string, bigint>> {
  const params = await client.getTransactionParams().do()
  const getters = listReadonlyGetters(spec)
  const values: Record<string, bigint> = {}

  for (const getter of getters) {
    const method = getAbiMethod(spec, getter.name)
    const atc = new algosdk.AtomicTransactionComposer()
    atc.addMethodCall({
      appID: appId,
      method,
      sender: ZERO_ADDRESS,
      signer: simulateSigner,
      suggestedParams: params,
    })
    const simulated = await atc.simulate(client)
    const group = simulated.simulateResponse.txnGroups[0]
    if (group?.failureMessage) {
      throw new Error(`${spec.name}.${getter.name} simulate failed: ${group.failureMessage}`)
    }
    const decoded = simulated.methodResults[0]?.returnValue
    if (decoded === undefined) {
      throw new Error(`${spec.name}.${getter.name} returned no ABI value`)
    }
    values[getter.name] = BigInt(decoded as bigint | number | string)
  }
  return values
}

function gettersFromGlobals(spec: Arc56Spec, globals: Record<string, bigint | Uint8Array | string>): Record<string, bigint> {
  const mapping: Record<string, string> = {
    get_total_locked: 'total_locked',
    get_total_minted: 'total_minted',
    get_outbound_nonce: 'outbound_nonce',
    get_paused: 'paused',
    get_peer_app_id: 'peer_app_id',
    get_per_tx_cap: 'per_tx_cap',
    get_epoch_cap: 'epoch_cap',
    get_threshold: 'threshold',
    get_guardian_count: 'guardian_count',
    get_bootstrapped: 'bootstrapped',
    get_rotation_nonce: 'rotation_nonce',
    get_guardian_epoch: 'guardian_epoch',
    get_bridged_asset_id: 'bridged_asset_id',
    get_transfer_ttl: 'transfer_ttl',
    get_admin_nonce: 'admin_nonce',
  }
  const values: Record<string, bigint> = {}
  for (const getter of listReadonlyGetters(spec)) {
    const globalKey = mapping[getter.name]
    const value = globalKey ? globals[globalKey] : undefined
    if (typeof value === 'bigint') values[getter.name] = value
  }
  return values
}

export async function readContractStatus(
  client: algosdk.Algodv2,
  spec: Arc56Spec,
  appId: number,
): Promise<ContractStatus> {
  try {
    const info = await client.getApplicationByID(appId).do()
    const globals = decodeGlobalState(spec, info.params?.globalState ?? [])
    try {
      const getters = await readReadonlyGetters(client, spec, appId)
      return { appId, specName: spec.name, getters, globals, getterSource: 'arc56-readonly' }
    } catch (error) {
      return {
        appId,
        specName: spec.name,
        getters: gettersFromGlobals(spec, globals),
        globals,
        getterSource: 'global-state',
        error: error instanceof Error ? error.message : String(error),
      }
    }
  } catch (error) {
    return {
      appId,
      specName: spec.name,
      getters: {},
      globals: {},
      getterSource: 'global-state',
      error: error instanceof Error ? error.message : String(error),
    }
  }
}

export async function readBridgeStatus(args: {
  algorand: algosdk.Algodv2
  voi: algosdk.Algodv2
  vaultAppId: number | null
  voiAppId: number | null
}): Promise<{ vault: ContractStatus | null; voi: ContractStatus | null }> {
  const vault = args.vaultAppId
    ? await readContractStatus(args.algorand, vaultSpec, args.vaultAppId)
    : null
  const voi = args.voiAppId ? await readContractStatus(args.voi, voiSpec, args.voiAppId) : null
  return { vault, voi }
}

export function getterOrGlobal(
  status: ContractStatus | null,
  getter: string,
  globalKey: string,
): bigint | null {
  if (!status) return null
  if (status.getters[getter] !== undefined) return status.getters[getter]!
  const global = status.globals[globalKey]
  return typeof global === 'bigint' ? global : null
}

function globalBytes(status: ContractStatus | null, key: string): Uint8Array | null {
  const value = status?.globals[key]
  return value instanceof Uint8Array ? value : null
}

function bytesEqual(a: Uint8Array | null, b: Uint8Array | null): boolean {
  if (!a || !b || a.length !== b.length) return false
  let diff = 0
  for (let i = 0; i < a.length; i += 1) diff |= a[i]! ^ b[i]!
  return diff === 0
}

export type PairingCheck = { ok: true } | { ok: false; mismatches: string[] }

export function checkPairedApps(args: {
  vault: ContractStatus | null
  voi: ContractStatus | null
  vaultAppId: number | null
  voiAppId: number | null
  configuredUsdcAssetId: bigint | null
}): PairingCheck {
  const mismatches: string[] = []
  if (!args.vaultAppId || !args.voiAppId) {
    return { ok: false, mismatches: ['Configure both the Algorand vault and Voi bridge App IDs'] }
  }
  if (!args.vault || (args.vault.error && Object.keys(args.vault.globals).length === 0)) {
    mismatches.push('Algorand vault status is unavailable')
  }
  if (!args.voi || (args.voi.error && Object.keys(args.voi.globals).length === 0)) {
    mismatches.push('Voi bridge status is unavailable')
  }
  if (mismatches.length > 0) return { ok: false, mismatches }

  const vaultPeer = getterOrGlobal(args.vault, 'get_peer_app_id', 'peer_app_id')
  const voiPeer = getterOrGlobal(args.voi, 'get_peer_app_id', 'peer_app_id')
  if (vaultPeer !== BigInt(args.voiAppId)) {
    mismatches.push(`Vault peer_app_id ${vaultPeer ?? 'missing'} does not match configured Voi app ${args.voiAppId}`)
  }
  if (voiPeer !== BigInt(args.vaultAppId)) {
    mismatches.push(`Voi bridge peer_app_id ${voiPeer ?? 'missing'} does not match configured vault app ${args.vaultAppId}`)
  }

  const vaultLocal = globalBytes(args.vault, 'local_genesis')
  const vaultPeerGenesis = globalBytes(args.vault, 'peer_genesis')
  const voiLocal = globalBytes(args.voi, 'local_genesis')
  const voiPeerGenesis = globalBytes(args.voi, 'peer_genesis')
  if (!bytesEqual(vaultLocal, voiPeerGenesis)) {
    mismatches.push('Vault local genesis hash does not match the Voi bridge peer genesis hash')
  }
  if (!bytesEqual(vaultPeerGenesis, voiLocal)) {
    mismatches.push('Vault peer genesis hash does not match the Voi bridge local genesis hash')
  }

  const vaultUsdc = typeof args.vault?.globals.usdc_asset_id === 'bigint' ? args.vault.globals.usdc_asset_id : null
  const voiUsdc =
    typeof args.voi?.globals.peer_usdc_asset_id === 'bigint' ? args.voi.globals.peer_usdc_asset_id : null
  if (vaultUsdc === null || voiUsdc === null || vaultUsdc !== voiUsdc) {
    mismatches.push(
      `Algorand USDC asset ID mismatch: vault ${vaultUsdc ?? 'missing'} vs Voi peer ${voiUsdc ?? 'missing'}`,
    )
  }
  if (args.configuredUsdcAssetId !== null && vaultUsdc !== null && vaultUsdc !== args.configuredUsdcAssetId) {
    mismatches.push(
      `Configured USDC asset ID ${args.configuredUsdcAssetId} does not match the vault asset ${vaultUsdc}`,
    )
  }

  return mismatches.length === 0 ? { ok: true } : { ok: false, mismatches }
}
