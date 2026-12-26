import { pera } from '@perawallet/use-wallet-pera'
import { defly } from '@txnlab/use-wallet-defly'
import { kibisis } from '@txnlab/use-wallet-kibisis'
import { lute } from '@galaxypay/use-wallet-lute'
import { NetworkConfigBuilder, WalletManager, type NetworkConfig } from '@txnlab/use-wallet-react'
import { allWalletNetworks, networkId, type ChainId, type EnvironmentId, type RpcEndpoint } from '../lib/networks'

export function buildNetworkConfig(local?: Partial<Record<ChainId, RpcEndpoint>>): Record<string, NetworkConfig> {
  const builder = new NetworkConfigBuilder()
  for (const network of allWalletNetworks(local)) {
    builder.addNetwork(network.id, {
      algod: {
        token: network.rpc.token,
        baseServer: network.rpc.baseServer,
        port: network.rpc.port,
      },
      genesisHash: network.genesisHash,
      genesisId: network.genesisId,
      isTestnet: network.isTestnet,
    })
  }
  return builder.build()
}

export function createWalletManager(
  local?: Partial<Record<ChainId, RpcEndpoint>>,
  environment: EnvironmentId = 'mainnet',
): WalletManager {
  return new WalletManager({
    wallets: [pera(), defly(), kibisis(), lute()],
    networks: buildNetworkConfig(local),
    defaultNetwork: networkId(environment, 'algorand'),
    options: {
      persistNetwork: false,
    },
  })
}
