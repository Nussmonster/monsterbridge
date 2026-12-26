import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import { useNetwork, useWallet } from '@txnlab/use-wallet-react'
import { clientFor } from '../lib/algod'
import {
  defaultConfig,
  loadConfig,
  localRpcMap,
  parseAppId,
  pinOfficialUsdc,
  saveConfig,
  sanitizeConfig,
  type AppConfig,
} from '../lib/config'
import { networkId, type ChainId, type EnvironmentId } from '../lib/networks'
import { readBridgeStatus, type ContractStatus } from '../lib/status'

type AppStateValue = {
  config: AppConfig
  setConfig: (next: AppConfig) => void
  vaultAppId: number | null
  voiAppId: number | null
  vaultStatus: ContractStatus | null
  voiStatus: ContractStatus | null
  statusError: string | null
  statusLoading: boolean
  refreshStatus: () => Promise<void>
  ensureChain: (chain: ChainId) => Promise<void>
  settingsOpen: boolean
  setSettingsOpen: (open: boolean) => void
}

const AppStateContext = createContext<AppStateValue | null>(null)

export function AppStateProvider({ children }: { children: ReactNode }) {
  const { activeNetwork, setActiveNetwork, updateAlgodConfig } = useNetwork()
  const { activeAddress } = useWallet()
  const [config, setConfigState] = useState<AppConfig>(() => loadConfig())
  const configRef = useRef(config)
  const activeNetworkRef = useRef(activeNetwork)
  const setActiveNetworkRef = useRef(setActiveNetwork)
  const updateAlgodConfigRef = useRef(updateAlgodConfig)
  configRef.current = config
  activeNetworkRef.current = activeNetwork
  setActiveNetworkRef.current = setActiveNetwork
  updateAlgodConfigRef.current = updateAlgodConfig
  const [vaultStatus, setVaultStatus] = useState<ContractStatus | null>(null)
  const [voiStatus, setVoiStatus] = useState<ContractStatus | null>(null)
  const [statusError, setStatusError] = useState<string | null>(null)
  const [statusLoading, setStatusLoading] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)

  const vaultAppId = parseAppId(config.vaultAppId)
  const voiAppId = parseAppId(config.voiAppId)

  const setConfig = useCallback((next: AppConfig) => {
    const sanitized = pinOfficialUsdc(sanitizeConfig(next) ?? next)
    setConfigState(sanitized)
    saveConfig(sanitized)
  }, [])

  const refreshStatus = useCallback(async () => {
    if (!vaultAppId && !voiAppId) {
      setVaultStatus(null)
      setVoiStatus(null)
      setStatusError(null)
      return
    }
    setStatusLoading(true)
    try {
      const local = localRpcMap(config)
      const result = await readBridgeStatus({
        algorand: clientFor(config.environment, 'algorand', local),
        voi: clientFor(config.environment, 'voi', local),
        vaultAppId,
        voiAppId,
        wallet: activeAddress,
      })
      setVaultStatus(result.vault)
      setVoiStatus(result.voi)
      setStatusError(result.vault?.error || result.voi?.error || null)
    } catch (error) {
      setStatusError(error instanceof Error ? error.message : String(error))
    } finally {
      setStatusLoading(false)
    }
  }, [config, vaultAppId, voiAppId, activeAddress])

  const ensureChain = useCallback(async (chain: ChainId) => {
    const current = configRef.current
    const id = networkId(current.environment, chain)
    if (current.environment === 'localnet') {
      const rpc = chain === 'algorand' ? current.localAlgorand : current.localVoi
      updateAlgodConfigRef.current(id, rpc)
    }
    if (activeNetworkRef.current !== id) {
      await setActiveNetworkRef.current(id)
    }
  }, [])

  useEffect(() => {
    void refreshStatus()
  }, [refreshStatus, activeAddress])

  useEffect(() => {
    void ensureChain('algorand')
  }, [config.environment, config.localAlgorand.baseServer, config.localAlgorand.token, config.localVoi.baseServer, config.localVoi.token, ensureChain])

  const value = useMemo(
    () => ({
      config,
      setConfig,
      vaultAppId,
      voiAppId,
      vaultStatus,
      voiStatus,
      statusError,
      statusLoading,
      refreshStatus,
      ensureChain,
      settingsOpen,
      setSettingsOpen,
    }),
    [
      config,
      setConfig,
      vaultAppId,
      voiAppId,
      vaultStatus,
      voiStatus,
      statusError,
      statusLoading,
      refreshStatus,
      ensureChain,
      settingsOpen,
    ],
  )

  return <AppStateContext.Provider value={value}>{children}</AppStateContext.Provider>
}

export function useAppState(): AppStateValue {
  const value = useContext(AppStateContext)
  if (!value) throw new Error('useAppState must be used within AppStateProvider')
  return value
}

export function switchEnvironment(config: AppConfig, environment: EnvironmentId): AppConfig {
  const defaults = defaultConfig(environment)
  return {
    ...defaults,
    localAlgorand: config.localAlgorand,
    localVoi: config.localVoi,
  }
}
