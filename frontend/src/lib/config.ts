import {
  ALGORAND_MAINNET_USDC,
  ALGORAND_TESTNET_USDC,
  MAINNET_BUSDC_ASSET_ID,
  MAINNET_VAULT_APP_ID,
  MAINNET_VOI_APP_ID,
} from './protocol'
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
  const value = (import.meta.env.VITE_DEFAULT_ENV || 'mainnet').toLowerCase()
  if (value === 'mainnet' || value === 'localnet' || value === 'testnet') return value
  return 'mainnet'
}

function envOrFallback(value: string | undefined, fallback: string): string {
  const trimmed = (value || '').trim()
  return trimmed || fallback
}

function envAppId(environment: EnvironmentId, chain: 'vault' | 'voi'): string {
  if (environment === 'mainnet') {
    return chain === 'vault'
      ? envOrFallback(import.meta.env.VITE_MAINNET_VAULT_APP_ID, MAINNET_VAULT_APP_ID.toString())
      : envOrFallback(import.meta.env.VITE_MAINNET_VOI_APP_ID, MAINNET_VOI_APP_ID.toString())
  }
  if (environment === 'localnet') {
    return (
      (chain === 'vault'
        ? import.meta.env.VITE_LOCALNET_VAULT_APP_ID
        : import.meta.env.VITE_LOCALNET_VOI_APP_ID) || ''
    ).trim()
  }
  return (
    (chain === 'vault' ? import.meta.env.VITE_TESTNET_VAULT_APP_ID : import.meta.env.VITE_TESTNET_VOI_APP_ID) || ''
  ).trim()
}

export function defaultBusdcAssetId(environment: EnvironmentId): string {
  if (environment === 'mainnet') {
    return envOrFallback(import.meta.env.VITE_MAINNET_BUSDC_ASSET_ID, MAINNET_BUSDC_ASSET_ID.toString())
  }
  if (environment === 'localnet') return (import.meta.env.VITE_LOCALNET_BUSDC_ASSET_ID || '').trim()
  return (import.meta.env.VITE_TESTNET_BUSDC_ASSET_ID || '').trim()
}

export function isOfficialUsdcPinned(environment: EnvironmentId): boolean {
  return environment === 'testnet' || environment === 'mainnet'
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
    busdcAssetId: defaultBusdcAssetId(environment),
    localAlgorand: defaultLocalRpc('algorand'),
    localVoi: defaultLocalRpc('voi'),
  }
}

function isEnvironmentId(value: unknown): value is EnvironmentId {
  return value === 'testnet' || value === 'mainnet' || value === 'localnet'
}

function asOptionalId(value: unknown): string | null {
  if (value === undefined || value === null || value === '') return ''
  if (typeof value !== 'string' && typeof value !== 'number') return null
  const text = String(value).trim()
  if (text === '') return ''
  return /^[1-9][0-9]*$/.test(text) ? text : null
}

function asRpcUrl(value: unknown): string | null {
  if (typeof value !== 'string' || value.trim() === '') return null
  try {
    const parsed = new URL(value.trim())
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
    return value.trim()
  } catch {
    return null
  }
}

function asToken(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function asPort(value: unknown): string | null {
  if (value === undefined || value === null) return ''
  if (typeof value !== 'string' && typeof value !== 'number') return null
  return String(value)
}

function sanitizeRpc(value: unknown, fallback: RpcEndpoint): RpcEndpoint | null {
  if (value === undefined) return fallback
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  const record = value as Record<string, unknown>
  const baseServer = record.baseServer === undefined ? fallback.baseServer : asRpcUrl(record.baseServer)
  const token = record.token === undefined ? fallback.token : asToken(record.token)
  const port = record.port === undefined ? fallback.port : asPort(record.port)
  if (baseServer === null || token === null || port === null) return null
  return { baseServer, token, port }
}

export function pinOfficialUsdc(config: AppConfig): AppConfig {
  if (!isOfficialUsdcPinned(config.environment)) return config
  return { ...config, usdcAssetId: defaultUsdcAssetId(config.environment) }
}

export function sanitizeConfig(input: unknown, fallback: AppConfig = defaultConfig()): AppConfig | null {
  if (!input || typeof input !== 'object' || Array.isArray(input)) return null
  const record = input as Record<string, unknown>
  const environment = record.environment === undefined ? fallback.environment : record.environment
  if (!isEnvironmentId(environment)) return null
  const defaults = defaultConfig(environment)
  const vaultAppId = record.vaultAppId === undefined ? defaults.vaultAppId : asOptionalId(record.vaultAppId)
  const voiAppId = record.voiAppId === undefined ? defaults.voiAppId : asOptionalId(record.voiAppId)
  const busdcAssetId = record.busdcAssetId === undefined ? defaults.busdcAssetId : asOptionalId(record.busdcAssetId)
  const usdcAssetId = isOfficialUsdcPinned(environment)
    ? defaultUsdcAssetId(environment)
    : record.usdcAssetId === undefined
      ? defaults.usdcAssetId
      : asOptionalId(record.usdcAssetId)
  const localAlgorand = sanitizeRpc(record.localAlgorand, defaults.localAlgorand)
  const localVoi = sanitizeRpc(record.localVoi, defaults.localVoi)
  if (
    vaultAppId === null ||
    voiAppId === null ||
    busdcAssetId === null ||
    usdcAssetId === null ||
    localAlgorand === null ||
    localVoi === null
  ) {
    return null
  }
  return pinOfficialUsdc({
    environment,
    vaultAppId,
    voiAppId,
    usdcAssetId,
    busdcAssetId,
    localAlgorand,
    localVoi,
  })
}

export function loadConfig(): AppConfig {
  const fallback = defaultConfig()
  if (typeof localStorage === 'undefined') return fallback
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return fallback
    const parsed: unknown = JSON.parse(raw)
    return sanitizeConfig(parsed, fallback) ?? fallback
  } catch {
    return fallback
  }
}

export function saveConfig(config: AppConfig): void {
  const sanitized = sanitizeConfig(config) ?? defaultConfig(config.environment)
  localStorage.setItem(STORAGE_KEY, JSON.stringify(sanitized))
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
