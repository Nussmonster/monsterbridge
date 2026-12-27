import algosdk from 'algosdk'
import {
  decodeGlobalState,
  getAbiMethod,
  getArc56Method,
  listReadonlyGetters,
  vaultSpec,
  voiSpec,
  type Arc56Spec,
} from './arc56'
import { flagBoxRef } from './boxes'
import { READONLY_SIMULATE_SENDER } from './protocol'

export type ContractStatus = {
  appId: number
  specName: string
  getters: Record<string, bigint>
  globals: Record<string, bigint | Uint8Array | string>
  getterSource: 'arc56-readonly' | 'global-state'
  walletFlagged?: boolean | null
  error?: string
}

const simulateSigner = algosdk.makeEmptyTransactionSigner()

function readonlySimulateRequest(): algosdk.modelsv2.SimulateRequest {
  return new algosdk.modelsv2.SimulateRequest({
    txnGroups: [],
    allowEmptySignatures: true,
    allowUnnamedResources: true,
  })
}

function decodeGetterValue(value: unknown): bigint {
  if (typeof value === 'boolean') return value ? 1n : 0n
  return BigInt(value as bigint | number | string)
}

export function listNoArgReadonlyGetters(spec: Arc56Spec) {
  return listReadonlyGetters(spec).filter(
    (method) =>
      method.args.length === 0 &&
      (method.returns.type === 'uint64' || method.returns.type === 'bool' || method.returns.type === 'byte'),
  )
}

const MAX_SIMULATE_GROUP = 16

export async function readReadonlyGetters(
  client: algosdk.Algodv2,
  spec: Arc56Spec,
  appId: number,
): Promise<Record<string, bigint>> {
  const params = await client.getTransactionParams().do()
  const getters = listNoArgReadonlyGetters(spec)
  const values: Record<string, bigint> = {}

  for (let offset = 0; offset < getters.length; offset += MAX_SIMULATE_GROUP) {
    const chunk = getters.slice(offset, offset + MAX_SIMULATE_GROUP)
    const atc = new algosdk.AtomicTransactionComposer()
    for (const getter of chunk) {
      atc.addMethodCall({
        appID: appId,
        method: getAbiMethod(spec, getter.name),
        sender: READONLY_SIMULATE_SENDER,
        signer: simulateSigner,
        suggestedParams: params,
      })
    }
    const simulated = await atc.simulate(client, readonlySimulateRequest())
    const group = simulated.simulateResponse.txnGroups[0]
    if (group?.failureMessage) {
      throw new Error(`${spec.name} readonly simulate failed: ${group.failureMessage}`)
    }
    chunk.forEach((getter, index) => {
      const decoded = simulated.methodResults[index]?.returnValue
      if (decoded === undefined) {
        throw new Error(`${spec.name}.${getter.name} returned no ABI value`)
      }
      values[getter.name] = decodeGetterValue(decoded)
    })
  }
  return values
}

export async function readIsWalletFlagged(
  client: algosdk.Algodv2,
  spec: Arc56Spec,
  appId: number,
  wallet: string,
): Promise<boolean> {
  const methodMeta = getArc56Method(spec, 'is_wallet_flagged')
  if (methodMeta.readonly !== true) {
    throw new Error(`${spec.name}.is_wallet_flagged must be a readonly ARC-56 getter`)
  }
  const params = await client.getTransactionParams().do()
  const method = getAbiMethod(spec, 'is_wallet_flagged')
  const atc = new algosdk.AtomicTransactionComposer()
  atc.addMethodCall({
    appID: appId,
    method,
    methodArgs: [wallet],
    sender: READONLY_SIMULATE_SENDER,
    signer: simulateSigner,
    suggestedParams: params,
    boxes: [flagBoxRef(appId, wallet)],
    appAccounts: [wallet],
  })
  const simulated = await atc.simulate(client, readonlySimulateRequest())
  const group = simulated.simulateResponse.txnGroups[0]
  if (group?.failureMessage) {
    throw new Error(`${spec.name}.is_wallet_flagged simulate failed: ${group.failureMessage}`)
  }
  const decoded = simulated.methodResults[0]?.returnValue
  if (typeof decoded === 'boolean') return decoded
  if (decoded === 0 || decoded === 0n || decoded === '0') return false
  if (decoded === 1 || decoded === 1n || decoded === '1') return true
  throw new Error(`${spec.name}.is_wallet_flagged returned a non-boolean value`)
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
    get_wallet_hourly_cap: 'wallet_hourly_cap',
    get_epoch_length: 'epoch_length',
    get_threshold: 'threshold',
    get_guardian_count: 'guardian_count',
    get_bootstrapped: 'bootstrapped',
    get_rotation_nonce: 'rotation_nonce',
    get_guardian_epoch: 'guardian_epoch',
    get_bridged_asset_id: 'bridged_asset_id',
    get_transfer_ttl: 'transfer_ttl',
    get_admin_nonce: 'admin_nonce',
    get_fee_bps: 'fee_bps',
    get_min_fee: 'min_fee',
    get_ops_reserve_cap: 'ops_reserve_cap',
    get_ops_reserve_balance: 'ops_reserve_balance',
    get_voi_liquidity_surplus: 'voi_liquidity_surplus',
  }
  const values: Record<string, bigint> = {}
  for (const getter of listNoArgReadonlyGetters(spec)) {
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
  wallet?: string | null,
): Promise<ContractStatus> {
  try {
    const info = await client.getApplicationByID(appId).do()
    const globals = decodeGlobalState(spec, info.params?.globalState ?? [])
    let getters: Record<string, bigint>
    let getterSource: ContractStatus['getterSource'] = 'arc56-readonly'
    let error: string | undefined
    try {
      getters = await readReadonlyGetters(client, spec, appId)
    } catch (getterError) {
      getters = gettersFromGlobals(spec, globals)
      getterSource = 'global-state'
      if (Object.keys(getters).length === 0) {
        error = getterError instanceof Error ? getterError.message : String(getterError)
      }
    }
    let walletFlagged: boolean | null = null
    if (wallet) {
      try {
        walletFlagged = await readIsWalletFlagged(client, spec, appId, wallet)
      } catch (flagError) {
        walletFlagged = null
        const message = flagError instanceof Error ? flagError.message : String(flagError)
        error = error ? `${error}; ${message}` : message
      }
    }
    return { appId, specName: spec.name, getters, globals, getterSource, walletFlagged, error }
  } catch (error) {
    return {
      appId,
      specName: spec.name,
      getters: {},
      globals: {},
      getterSource: 'global-state',
      walletFlagged: null,
      error: error instanceof Error ? error.message : String(error),
    }
  }
}

export async function readBridgeStatus(args: {
  algorand: algosdk.Algodv2
  voi: algosdk.Algodv2
  vaultAppId: number | null
  voiAppId: number | null
  wallet?: string | null
}): Promise<{ vault: ContractStatus | null; voi: ContractStatus | null }> {
  const [vault, voi] = await Promise.all([
    args.vaultAppId ? readContractStatus(args.algorand, vaultSpec, args.vaultAppId, args.wallet) : Promise.resolve(null),
    args.voiAppId ? readContractStatus(args.voi, voiSpec, args.voiAppId, args.wallet) : Promise.resolve(null),
  ])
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

export function globalUint(status: ContractStatus | null, key: string): bigint | null {
  const value = status?.globals[key]
  return typeof value === 'bigint' ? value : null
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
