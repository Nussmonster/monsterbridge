import { formatMicroUsdc } from '../lib/amounts'
import { getterOrGlobal, type ContractStatus } from '../lib/status'
import { useAppState } from '../state/AppState'

function flag(value: bigint | null): string {
  if (value === null) return '—'
  return value === 0n ? 'no' : 'yes'
}

function amount(value: bigint | null): string {
  if (value === null) return '—'
  return `${formatMicroUsdc(value)} (${value.toString()} µ)`
}

function plain(value: bigint | null): string {
  return value === null ? '—' : value.toString()
}

export function StatusPanel() {
  const { vaultAppId, voiAppId, vaultStatus, voiStatus, statusLoading, statusError, refreshStatus, setSettingsOpen } =
    useAppState()

  if (!vaultAppId && !voiAppId) {
    return (
      <section className="rounded-2xl border border-[var(--line)] bg-[var(--bg-card)] p-6">
        <h2 className="text-xl font-semibold">Live security and contract status</h2>
        <p className="mt-3 text-[var(--muted)]">
          Configure App IDs to read live ARC-56 readonly getters. This panel never invents balances, TVL, or
          history.
        </p>
        <button
          className="mt-4 rounded-lg bg-[var(--algo)] px-4 py-2 text-sm font-medium text-[#04221c]"
          onClick={() => setSettingsOpen(true)}
          type="button"
        >
          Configure App IDs
        </button>
      </section>
    )
  }

  return (
    <section className="rounded-2xl border border-[var(--line)] bg-[var(--bg-card)] p-6">
      <div className="mb-4 flex items-center justify-between gap-3">
        <h2 className="text-xl font-semibold">Live security and contract status</h2>
        <button
          className="rounded-lg border border-[var(--line)] px-3 py-1.5 text-sm"
          onClick={() => void refreshStatus()}
          type="button"
        >
          {statusLoading ? 'Refreshing…' : 'Refresh'}
        </button>
      </div>
      {statusError ? <p className="mb-4 text-sm text-[var(--danger)]">{statusError}</p> : null}
      <div className="grid gap-4 md:grid-cols-2">
        <ContractCard title="Algorand vault" appId={vaultAppId} status={vaultStatus} lockedLabel="total locked" lockedGetter="get_total_locked" lockedGlobal="total_locked" />
        <ContractCard title="Voi bridge" appId={voiAppId} status={voiStatus} lockedLabel="total minted" lockedGetter="get_total_minted" lockedGlobal="total_minted" />
      </div>
    </section>
  )
}

function ContractCard({
  title,
  appId,
  status,
  lockedLabel,
  lockedGetter,
  lockedGlobal,
}: {
  title: string
  appId: number | null
  status: ContractStatus | null
  lockedLabel: string
  lockedGetter: string
  lockedGlobal: string
}) {
  if (!appId) {
    return (
      <div className="rounded-xl border border-[var(--line)] p-4">
        <h3 className="font-medium">{title}</h3>
        <p className="mt-2 text-sm text-[var(--muted)]">Configure App IDs to load this contract.</p>
      </div>
    )
  }
  if (!status) {
    return (
      <div className="rounded-xl border border-[var(--line)] p-4">
        <h3 className="font-medium">{title}</h3>
        <p className="mt-2 text-sm text-[var(--muted)]">Waiting for chain read…</p>
      </div>
    )
  }

  const rows: Array<[string, string]> = [
    ['bootstrapped', flag(getterOrGlobal(status, 'get_bootstrapped', 'bootstrapped'))],
    ['paused', flag(getterOrGlobal(status, 'get_paused', 'paused'))],
    ['guardian epoch', plain(getterOrGlobal(status, 'get_guardian_epoch', 'guardian_epoch'))],
    ['threshold / guardians', `${plain(getterOrGlobal(status, 'get_threshold', 'threshold'))} / ${plain(getterOrGlobal(status, 'get_guardian_count', 'guardian_count'))}`],
    ['per tx cap', amount(getterOrGlobal(status, 'get_per_tx_cap', 'per_tx_cap'))],
    ['epoch cap', amount(getterOrGlobal(status, 'get_epoch_cap', 'epoch_cap'))],
    ['rotation nonce', plain(getterOrGlobal(status, 'get_rotation_nonce', 'rotation_nonce'))],
    ['admin nonce', plain(getterOrGlobal(status, 'get_admin_nonce', 'admin_nonce'))],
    ['transfer ttl (seconds)', plain(getterOrGlobal(status, 'get_transfer_ttl', 'transfer_ttl'))],
    [lockedLabel, amount(getterOrGlobal(status, lockedGetter, lockedGlobal))],
    ['outbound nonce', plain(getterOrGlobal(status, 'get_outbound_nonce', 'outbound_nonce'))],
    ['peer app id', plain(getterOrGlobal(status, 'get_peer_app_id', 'peer_app_id'))],
  ]
  if (status.getters.get_bridged_asset_id !== undefined || status.globals.bridged_asset_id !== undefined) {
    rows.push(['bridged asset id', plain(getterOrGlobal(status, 'get_bridged_asset_id', 'bridged_asset_id'))])
  }

  return (
    <div className="rounded-xl border border-[var(--line)] p-4">
      <div className="mb-3 flex items-baseline justify-between">
        <h3 className="font-medium">{title}</h3>
        <span className="mono text-xs text-[var(--muted)]">app {appId}</span>
      </div>
      <p className="mb-3 text-xs text-[var(--muted)]">
        Source: {status.getterSource === 'arc56-readonly' ? 'ARC-56 readonly getters' : 'ARC-56 global state keys'}
      </p>
      {status.error ? <p className="mb-3 text-sm text-[var(--danger)]">{status.error}</p> : null}
      <dl className="grid gap-2 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex items-start justify-between gap-4 border-b border-[var(--line)] pb-2">
            <dt className="text-[var(--muted)]">{label}</dt>
            <dd className="mono text-right">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}
