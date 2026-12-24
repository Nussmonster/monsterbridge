import { useNetwork, useWallet } from '@txnlab/use-wallet-react'
import { useAppState } from '../state/AppState'
import type { ChainId } from '../lib/networks'

type WalletModalProps = {
  open: boolean
  onClose: () => void
}

export function WalletModal({ open, onClose }: WalletModalProps) {
  const { wallets, isReady } = useWallet()
  const { activeNetwork } = useNetwork()
  const { ensureChain } = useAppState()

  if (!open) return null

  const connectOn = async (chain: ChainId, walletId: string) => {
    await ensureChain(chain)
    const wallet = wallets.find((item) => item.id === walletId)
    await wallet?.connect()
    onClose()
  }

  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/60 p-4">
      <div className="w-full max-w-lg rounded-2xl border border-[var(--line)] bg-[var(--bg-elev)] p-5 shadow-2xl">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold">Connect an AVM wallet</h2>
          <button className="text-sm text-[var(--muted)]" onClick={onClose} type="button">
            Close
          </button>
        </div>
        <p className="mb-4 text-sm text-[var(--muted)]">
          Active wallet network: <span className="mono text-[var(--text)]">{activeNetwork}</span>. Pera, Defly,
          Kibisis, and Lute are available. Switch chain before connecting if the wallet session is chain-specific.
        </p>
        {!isReady ? <p>Loading wallet adapters…</p> : null}
        <div className="grid gap-3">
          {wallets.map((wallet) => (
            <div key={wallet.id} className="rounded-xl border border-[var(--line)] p-3">
              <div className="mb-2 font-medium">{wallet.metadata.name}</div>
              <div className="flex gap-2">
                <button
                  className="rounded-lg bg-[var(--algo)] px-3 py-1.5 text-sm text-[#04221c]"
                  onClick={() => void connectOn('algorand', wallet.id)}
                  type="button"
                >
                  Algorand
                </button>
                <button
                  className="rounded-lg bg-[var(--voi)] px-3 py-1.5 text-sm text-[#2a1b05]"
                  onClick={() => void connectOn('voi', wallet.id)}
                  type="button"
                >
                  Voi
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
