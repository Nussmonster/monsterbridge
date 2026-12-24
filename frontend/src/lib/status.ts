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
