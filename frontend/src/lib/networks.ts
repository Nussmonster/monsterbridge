export type EnvironmentId = 'testnet' | 'mainnet' | 'localnet'
export type ChainId = 'algorand' | 'voi'

export type RpcEndpoint = {
  baseServer: string
  port: string
  token: string
}

export type ChainNetwork = {
  id: string
  chain: ChainId
  environment: EnvironmentId
  label: string
  rpc: RpcEndpoint
  genesisHash?: string
  genesisId?: string
  isTestnet: boolean
}

export const ALGORAND_TESTNET_RPC: RpcEndpoint = {
  baseServer: 'https://testnet-api.algonode.cloud',
  port: '443',
  token: '',
}

export const ALGORAND_MAINNET_RPC: RpcEndpoint = {
  baseServer: 'https://mainnet-api.algonode.cloud',
  port: '443',
  token: '',
}

export const VOI_TESTNET_RPC: RpcEndpoint = {
  baseServer: 'https://testnet-api.voi.nodely.dev',
  port: '443',
  token: '',
}

export const VOI_MAINNET_RPC: RpcEndpoint = {
  baseServer: 'https://mainnet-api.voi.nodely.dev',
  port: '443',
  token: '',
}

export const VOI_TESTNET_GENESIS = {
  genesisHash: 'IXnoWtviVVJW5LGivNFc0Dq14V3kqaXuK2u5OQrdVZo=',
  genesisId: 'voitest-v1',
}

export const VOI_MAINNET_GENESIS = {
  genesisHash: 'r20fSQI8gWe/kFZziNonSPCXLwcQmH/nxROvnnueWOk=',
  genesisId: 'voimain-v1.0',
}

export function networkId(environment: EnvironmentId, chain: ChainId): string {
  return `${chain}-${environment}`
}

export function defaultLocalRpc(chain: ChainId): RpcEndpoint {
  if (chain === 'algorand') {
    return {
      baseServer: import.meta.env.VITE_LOCALNET_ALGORAND_ALGOD || 'http://localhost:4001',
      port: '',
      token:
        import.meta.env.VITE_LOCALNET_ALGORAND_TOKEN ||
        'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
    }
  }
  return {
    baseServer: import.meta.env.VITE_LOCALNET_VOI_ALGOD || 'http://localhost:4002',
    port: '',
    token:
      import.meta.env.VITE_LOCALNET_VOI_TOKEN ||
      'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
  }
}

export function rpcFor(environment: EnvironmentId, chain: ChainId, local?: Partial<Record<ChainId, RpcEndpoint>>): RpcEndpoint {
  if (environment === 'localnet') {
    return local?.[chain] ?? defaultLocalRpc(chain)
  }
  if (chain === 'algorand') {
    return environment === 'mainnet' ? ALGORAND_MAINNET_RPC : ALGORAND_TESTNET_RPC
  }
  return environment === 'mainnet' ? VOI_MAINNET_RPC : VOI_TESTNET_RPC
}

export function buildChainNetwork(
  environment: EnvironmentId,
  chain: ChainId,
  local?: Partial<Record<ChainId, RpcEndpoint>>,
): ChainNetwork {
  const rpc = rpcFor(environment, chain, local)
  const network: ChainNetwork = {
    id: networkId(environment, chain),
    chain,
    environment,
    label: `${chain === 'algorand' ? 'Algorand' : 'Voi'} ${environment}`,
    rpc,
    isTestnet: environment !== 'mainnet',
  }
  if (chain === 'voi' && environment === 'testnet') {
    network.genesisHash = VOI_TESTNET_GENESIS.genesisHash
    network.genesisId = VOI_TESTNET_GENESIS.genesisId
  }
  if (chain === 'voi' && environment === 'mainnet') {
    network.genesisHash = VOI_MAINNET_GENESIS.genesisHash
    network.genesisId = VOI_MAINNET_GENESIS.genesisId
  }
  return network
}

export function allWalletNetworks(local?: Partial<Record<ChainId, RpcEndpoint>>): ChainNetwork[] {
  const environments: EnvironmentId[] = ['testnet', 'mainnet', 'localnet']
  const chains: ChainId[] = ['algorand', 'voi']
  return environments.flatMap((environment) => chains.map((chain) => buildChainNetwork(environment, chain, local)))
}
