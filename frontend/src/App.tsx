import { useState } from 'react'
import { Header } from './components/Header'
import { WalletModal } from './components/WalletModal'
import { SettingsDrawer } from './components/SettingsDrawer'
import { BridgePanel } from './components/BridgePanel'
import { ClaimPanel } from './components/ClaimPanel'
import { RefundPanel } from './components/RefundPanel'
import { StatusPanel } from './components/StatusPanel'
import { useAppState } from './state/AppState'

type Tab = 'bridge' | 'claim' | 'refund' | 'status'

export default function App() {
  const [tab, setTab] = useState<Tab>('bridge')
  const [walletOpen, setWalletOpen] = useState(false)
  const { config } = useAppState()

  return (
    <div className="min-h-screen">
      <Header onConnect={() => setWalletOpen(true)} />
      {config.environment === 'mainnet' ? (
        <div className="border-b border-[rgba(255,122,122,0.35)] bg-[rgba(255,122,122,0.12)] px-4 py-3 text-sm text-[#ffd0d0]">
          Mainnet contracts are not third-party audited. Use only with configured App IDs after an independent
          audit, guardian ceremony, and operational review.
        </div>
      ) : null}
      <main className="mx-auto grid max-w-6xl gap-6 px-4 py-6">
        <nav className="flex flex-wrap gap-2">
          {(
            [
              ['bridge', 'Bridge'],
              ['claim', 'Claim / Attestation'],
              ['refund', 'Refund'],
              ['status', 'Security status'],
            ] as Array<[Tab, string]>
          ).map(([id, label]) => (
            <button
              key={id}
              className={`rounded-full px-4 py-2 text-sm ${tab === id ? 'bg-white text-[#071016]' : 'border border-[var(--line)]'}`}
              onClick={() => setTab(id)}
              type="button"
            >
              {label}
            </button>
          ))}
        </nav>
        {tab === 'bridge' ? <BridgePanel /> : null}
        {tab === 'claim' ? <ClaimPanel /> : null}
        {tab === 'refund' ? <RefundPanel /> : null}
        {tab === 'status' ? <StatusPanel /> : null}
        {tab !== 'status' ? <StatusPanel /> : null}
      </main>
      <WalletModal open={walletOpen} onClose={() => setWalletOpen(false)} />
      <SettingsDrawer />
    </div>
  )
}
