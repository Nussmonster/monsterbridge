import algosdk from 'algosdk'
import vaultSpecJson from '@artifacts/AlgorandUsdcVault.arc56.json'
import voiSpecJson from '@artifacts/VoiUsdcBridge.arc56.json'
import { base64ToBytes, bytesToBase64 } from './bytes'

export type Arc56MethodArg = {
  type: string
  name?: string
}

export type Arc56Method = {
  name: string
  args: Arc56MethodArg[]
  returns: { type: string }
  readonly?: boolean
  actions?: { create?: string[]; call?: string[] }
}

export type Arc56StateKey = {
  keyType: string
  valueType: string
  key: string
}

export type Arc56Spec = {
  name: string
  arcs?: number[]
  methods: Arc56Method[]
  state: {
    schema: {
      global: { ints: number; bytes: number }
      local: { ints: number; bytes: number }
    }
    keys: {
      global: Record<string, Arc56StateKey>
      local: Record<string, Arc56StateKey>
      box: Record<string, Arc56StateKey>
    }
  }
}

export const vaultSpec = vaultSpecJson as Arc56Spec
export const voiSpec = voiSpecJson as Arc56Spec

export function methodSignature(method: Arc56Method): string {
  const args = method.args.map((arg) => arg.type).join(',')
  return `${method.name}(${args})${method.returns.type}`
}

export function getArc56Method(spec: Arc56Spec, name: string): Arc56Method {
  const method = spec.methods.find((item) => item.name === name)
  if (!method) {
    throw new Error(`${spec.name} ARC-56 spec is missing method ${name}`)
  }
  return method
}

export function getAbiMethod(spec: Arc56Spec, name: string): algosdk.ABIMethod {
  return algosdk.ABIMethod.fromSignature(methodSignature(getArc56Method(spec, name)))
}

export function listMethodNames(spec: Arc56Spec): string[] {
  return spec.methods.map((method) => method.name)
}

export function listReadonlyGetters(spec: Arc56Spec): Arc56Method[] {
  return spec.methods.filter((method) => method.readonly === true)
}

export function namedBoxKey(spec: Arc56Spec, boxName: string): Uint8Array {
  const entry = spec.state.keys.box[boxName]
  if (!entry) {
    throw new Error(`${spec.name} ARC-56 spec is missing box ${boxName}`)
  }
  return base64ToBytes(entry.key)
}

export function globalStateKeyBytes(spec: Arc56Spec, field: string): Uint8Array {
  const entry = spec.state.keys.global[field]
  if (!entry) {
    throw new Error(`${spec.name} ARC-56 spec is missing global key ${field}`)
  }
  return base64ToBytes(entry.key)
}

function stateKeyId(key: string | Uint8Array): string {
  if (typeof key === 'string') return key
  return bytesToBase64(key)
}

export function decodeGlobalState(
  spec: Arc56Spec,
  globalState: Array<{
    key: string | Uint8Array
    value: { type: number; bytes?: string | Uint8Array; uint?: number | bigint }
  }>,
): Record<string, bigint | Uint8Array | string> {
  const byEncodedKey = new Map<string, (typeof globalState)[number]['value']>()
  for (const item of globalState) {
    byEncodedKey.set(stateKeyId(item.key), item.value)
  }
  const decoded: Record<string, bigint | Uint8Array | string> = {}
  for (const [field, meta] of Object.entries(spec.state.keys.global)) {
    const value = byEncodedKey.get(meta.key)
    if (!value) continue
    if (meta.valueType === 'AVMUint64') {
      decoded[field] = BigInt(value.uint ?? 0)
    } else if (value.bytes) {
      decoded[field] = typeof value.bytes === 'string' ? base64ToBytes(value.bytes) : value.bytes
    }
  }
  return decoded
}

export function assertExpectedBridgeMethods(): void {
  for (const name of [
    'lock',
    'release',
    'refund',
    'get_paused',
    'get_bootstrapped',
    'get_per_tx_cap',
    'get_epoch_cap',
    'get_wallet_hourly_cap',
    'get_epoch_length',
    'is_wallet_flagged',
    'get_fee_bps',
    'get_min_fee',
    'get_ops_reserve_balance',
    'get_ops_reserve_cap',
    'get_voi_liquidity_surplus',
    'get_ops_treasury',
    'get_voi_liquidity_treasury',
    'set_fee_config',
    'withdraw_ops_reserve',
    'sweep_voi_liquidity',
  ]) {
    getArc56Method(vaultSpec, name)
  }
  for (const name of [
    'mint',
    'burn',
    'refund',
    'get_paused',
    'get_bootstrapped',
    'get_per_tx_cap',
    'get_epoch_cap',
    'get_wallet_hourly_cap',
    'get_epoch_length',
    'is_wallet_flagged',
    'get_bridged_asset_id',
    'get_fee_bps',
    'get_min_fee',
    'get_ops_reserve_balance',
    'get_ops_reserve_cap',
    'get_voi_liquidity_surplus',
    'get_ops_treasury',
    'get_voi_liquidity_treasury',
    'set_fee_config',
    'withdraw_ops_reserve',
    'sweep_voi_liquidity',
  ]) {
    getArc56Method(voiSpec, name)
  }
}
