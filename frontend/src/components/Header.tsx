import { useWallet } from '@txnlab/use-wallet-react'
import { shortenAddress } from '../lib/address'
import { useAppState } from '../state/AppState'
import type { EnvironmentId } from '../lib/networks'
import { switchEnvironment } from '../state/AppState'

type HeaderProps = {
  onConnect: () => void
}

export function Header({ onConnect }: HeaderProps) {
  const { activeAddress, activeWallet, isReady } = useWallet()
  const { config, setConfig, setSettingsOpen } = useAppState()

  return (
    <header className="border-b border-[var(--line)] bg-[rgba(7,16,22,0.82)] backdrop-blur">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-4 py-4">
        <div>
          <p className="text-xs uppercase tracking-[0.22em] text-[var(--algo)]">AVM USDC bridge</p>
          <h1 className="text-2xl font-semibold">Monsterbridge</h1>
          <p className="text-sm text-[var(--muted)]">Algorand USDC ↔ Voi bUSDC · ARC-56 driven</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-sm text-[var(--muted)]">
            Network
            <select
              className="ml-2 rounded-lg border border-[var(--line)] bg-[var(--bg-card)] px-3 py-2 text-[var(--text)]"
              value={config.environment}
              onChange={(event) => setConfig(switchEnvironment(config, event.target.value as EnvironmentId))}
            >
              <option value="testnet">Testnet</option>
              <option value="mainnet">Mainnet</option>
              <option value="localnet">LocalNet</option>
            </select>
          </label>
          <button
            className="rounded-lg border border-[var(--line)] px-3 py-2 text-sm hover:border-[var(--algo)]"
            onClick={() => setSettingsOpen(true)}
            type="button"
          >
            Settings
          </button>
          {activeAddress ? (
            <button
              className="rounded-lg bg-[var(--algo)] px-3 py-2 text-sm font-medium text-[#04221c]"
              onClick={() => void activeWallet?.disconnect()}
              type="button"
            >
              {shortenAddress(activeAddress)}
            </button>
          ) : (
            <button
              className="rounded-lg bg-[var(--algo)] px-3 py-2 text-sm font-medium text-[#04221c] disabled:opacity-50"
              onClick={onConnect}
              disabled={!isReady}
              type="button"
            >
              Connect wallet
            </button>
          )}
        </div>
      </div>
    </header>
  )
}
