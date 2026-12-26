/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_DEFAULT_ENV?: string
  readonly VITE_TESTNET_VAULT_APP_ID?: string
  readonly VITE_TESTNET_VOI_APP_ID?: string
  readonly VITE_MAINNET_VAULT_APP_ID?: string
  readonly VITE_MAINNET_VOI_APP_ID?: string
  readonly VITE_MAINNET_BUSDC_ASSET_ID?: string
  readonly VITE_TESTNET_BUSDC_ASSET_ID?: string
  readonly VITE_LOCALNET_VAULT_APP_ID?: string
  readonly VITE_LOCALNET_VOI_APP_ID?: string
  readonly VITE_LOCALNET_ALGORAND_ALGOD?: string
  readonly VITE_LOCALNET_ALGORAND_TOKEN?: string
  readonly VITE_LOCALNET_VOI_ALGOD?: string
  readonly VITE_LOCALNET_VOI_TOKEN?: string
  readonly VITE_LOCALNET_USDC_ASSET_ID?: string
  readonly VITE_LOCALNET_BUSDC_ASSET_ID?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
