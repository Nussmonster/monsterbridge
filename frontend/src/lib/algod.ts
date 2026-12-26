import algosdk from 'algosdk'
import { rpcFor, type ChainId, type EnvironmentId, type RpcEndpoint } from './networks'

export function createAlgodClient(rpc: RpcEndpoint): algosdk.Algodv2 {
  return new algosdk.Algodv2(rpc.token, rpc.baseServer, rpc.port)
}

export function clientFor(
  environment: EnvironmentId,
  chain: ChainId,
  local?: Partial<Record<ChainId, RpcEndpoint>>,
): algosdk.Algodv2 {
  return createAlgodClient(rpcFor(environment, chain, local))
}

export async function genesisHashBytes(client: algosdk.Algodv2): Promise<Uint8Array> {
  const params = await client.getTransactionParams().do()
  const hash = params.genesisHash
  if (hash instanceof Uint8Array) return hash
  if (typeof hash === 'string') {
    const binary = atob(hash)
    const out = new Uint8Array(binary.length)
    for (let i = 0; i < binary.length; i += 1) out[i] = binary.charCodeAt(i)
    return out
  }
  throw new Error('algod did not return a genesis hash')
}

export async function currentRound(client: algosdk.Algodv2): Promise<bigint> {
  const status = await client.status().do()
  return BigInt(status.lastRound)
}

export async function latestTimestamp(client: algosdk.Algodv2): Promise<bigint> {
  const round = await currentRound(client)
  const response = await client.block(Number(round)).do()
  const timestamp = response.block?.header?.timestamp
  if (timestamp === undefined || timestamp === null) {
    throw new Error('algod block header did not include a timestamp')
  }
  return BigInt(timestamp)
}

export async function readTransferRecord(
  client: algosdk.Algodv2,
  appId: number,
  boxName: Uint8Array,
): Promise<Uint8Array> {
  const box = await client.getApplicationBoxByName(appId, boxName).do()
  const value = box.value
  if (value instanceof Uint8Array) return value
  if (typeof value === 'string') {
    const binary = atob(value)
    const out = new Uint8Array(binary.length)
    for (let i = 0; i < binary.length; i += 1) out[i] = binary.charCodeAt(i)
    return out
  }
  throw new Error('algod returned an empty transfer box')
}

export async function assetHolding(
  client: algosdk.Algodv2,
  address: string,
  assetId: bigint,
): Promise<{ optedIn: boolean; amount: bigint }> {
  const info = await client.accountInformation(address).do()
  const assets = info.assets ?? []
  const holding = assets.find((item) => BigInt(item.assetId) === assetId)
  if (!holding) return { optedIn: false, amount: 0n }
  return { optedIn: true, amount: BigInt(holding.amount) }
}
