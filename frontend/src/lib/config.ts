import { ALGORAND_MAINNET_USDC, ALGORAND_TESTNET_USDC } from './protocol'
import { defaultLocalRpc, type ChainId, type EnvironmentId, type RpcEndpoint } from './networks'

export type AppConfig = {
  environment: EnvironmentId
  vaultAppId: string
  voiAppId: string
  usdcAssetId: string
  busdcAssetId: string
  localAlgorand: RpcEndpoint
  localVoi: RpcEndpoint
}

const STORAGE_KEY = 'monsterbridge.config.v1'

function envDefaultEnvironment(): EnvironmentId {
  const value = (import.meta.env.VITE_DEFAULT_ENV || 'testnet').toLowerCase()
  if (value === 'mainnet' || value === 'localnet' || value === 'testnet') return value
  return 'testnet'
}

function envAppId(environment: EnvironmentId, chain: 'vault' | 'voi'): string {
  const key =
    environment === 'mainnet'
      ? chain === 'vault'
        ? import.meta.env.VITE_MAINNET_VAULT_APP_ID
        : import.meta.env.VITE_MAINNET_VOI_APP_ID
      : environment === 'localnet'
        ? chain === 'vault'
          ? import.meta.env.VITE_LOCALNET_VAULT_APP_ID
          : import.meta.env.VITE_LOCALNET_VOI_APP_ID
        : chain === 'vault'
          ? import.meta.env.VITE_TESTNET_VAULT_APP_ID
          : import.meta.env.VITE_TESTNET_VOI_APP_ID
  return (key || '').trim()
}

export function defaultUsdcAssetId(environment: EnvironmentId): string {
  if (environment === 'mainnet') return ALGORAND_MAINNET_USDC.toString()
  if (environment === 'testnet') return ALGORAND_TESTNET_USDC.toString()
  return (import.meta.env.VITE_LOCALNET_USDC_ASSET_ID || '').trim()
}

export function defaultConfig(environment: EnvironmentId = envDefaultEnvironment()): AppConfig {
  return {
    environment,
    vaultAppId: envAppId(environment, 'vault'),
    voiAppId: envAppId(environment, 'voi'),
    usdcAssetId: defaultUsdcAssetId(environment),
    busdcAssetId: environment === 'localnet' ? (import.meta.env.VITE_LOCALNET_BUSDC_ASSET_ID || '').trim() : '',
    localAlgorand: defaultLocalRpc('algorand'),
    localVoi: defaultLocalRpc('voi'),
  }
}

export function loadConfig(): AppConfig {
  const fallback = defaultConfig()
  if (typeof localStorage === 'undefined') return fallback
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return fallback
    const parsed = JSON.parse(raw) as Partial<AppConfig>
    const environment = parsed.environment ?? fallback.environment
    const defaults = defaultConfig(environment)
    return {
      ...defaults,
      ...parsed,
      environment,
      localAlgorand: { ...defaults.localAlgorand, ...parsed.localAlgorand },
      localVoi: { ...defaults.localVoi, ...parsed.localVoi },
    }
  } catch {
    return fallback
  }
}

export function saveConfig(config: AppConfig): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(config))
}

export function parseAppId(value: string): number | null {
  const trimmed = value.trim()
  if (!/^[1-9][0-9]*$/.test(trimmed)) return null
  const parsed = Number(trimmed)
  return Number.isSafeInteger(parsed) ? parsed : null
}

export function parseAssetId(value: string): bigint | null {
  const trimmed = value.trim()
  if (!/^[1-9][0-9]*$/.test(trimmed)) return null
  return BigInt(trimmed)
}

export function localRpcMap(config: AppConfig): Partial<Record<ChainId, RpcEndpoint>> {
  return {
    algorand: config.localAlgorand,
    voi: config.localVoi,
  }
}
