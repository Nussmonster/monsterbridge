import { isOfficialUsdcPinned } from '../lib/config'
import { useAppState } from '../state/AppState'

export function SettingsDrawer() {
  const { config, setConfig, settingsOpen, setSettingsOpen, refreshStatus } = useAppState()
  if (!settingsOpen) return null

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/50">
      <aside className="h-full w-full max-w-md overflow-y-auto border-l border-[var(--line)] bg-[var(--bg-elev)] p-5">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold">App IDs and RPC</h2>
          <button className="text-sm text-[var(--muted)]" onClick={() => setSettingsOpen(false)} type="button">
            Close
          </button>
        </div>
        <p className="mb-4 text-sm text-[var(--muted)]">
          Values persist in this browser. Mainnet App IDs and ASA IDs ship as built-in defaults and can be
          overridden with environment variables.
        </p>
        <div className="grid gap-3">
          <Field
            label="Algorand vault app ID"
            value={config.vaultAppId}
            onChange={(vaultAppId) => setConfig({ ...config, vaultAppId })}
          />
          <Field
            label="Voi bridge app ID"
            value={config.voiAppId}
            onChange={(voiAppId) => setConfig({ ...config, voiAppId })}
          />
          <Field
            label={
              isOfficialUsdcPinned(config.environment)
                ? 'Algorand USDC asset ID (pinned for this network)'
                : 'Algorand USDC asset ID'
            }
            value={config.usdcAssetId}
            readOnly={isOfficialUsdcPinned(config.environment)}
            onChange={(usdcAssetId) => setConfig({ ...config, usdcAssetId })}
          />
          <Field
            label="Voi bUSDC asset ID (optional override)"
            value={config.busdcAssetId}
            onChange={(busdcAssetId) => setConfig({ ...config, busdcAssetId })}
          />
          {config.environment === 'localnet' ? (
            <>
              <Field
                label="Local Algorand algod URL"
                value={config.localAlgorand.baseServer}
                onChange={(baseServer) =>
                  setConfig({ ...config, localAlgorand: { ...config.localAlgorand, baseServer } })
                }
              />
              <Field
                label="Local Algorand algod token"
                value={config.localAlgorand.token}
                onChange={(token) => setConfig({ ...config, localAlgorand: { ...config.localAlgorand, token } })}
              />
              <Field
                label="Local Voi algod URL"
                value={config.localVoi.baseServer}
                onChange={(baseServer) => setConfig({ ...config, localVoi: { ...config.localVoi, baseServer } })}
              />
              <Field
                label="Local Voi algod token"
                value={config.localVoi.token}
                onChange={(token) => setConfig({ ...config, localVoi: { ...config.localVoi, token } })}
              />
            </>
          ) : null}
        </div>
        <button
          className="mt-5 rounded-lg bg-[var(--algo)] px-4 py-2 text-sm font-medium text-[#04221c]"
          onClick={() => {
            void refreshStatus()
            setSettingsOpen(false)
          }}
          type="button"
        >
          Save and refresh
        </button>
      </aside>
    </div>
  )
}

function Field({
  label,
  value,
  onChange,
  readOnly = false,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  readOnly?: boolean
}) {
  return (
    <label className="grid gap-1 text-sm">
      <span className="text-[var(--muted)]">{label}</span>
      <input
        className="rounded-lg border border-[var(--line)] bg-[var(--bg-card)] px-3 py-2 disabled:opacity-70"
        value={value}
        readOnly={readOnly}
        disabled={readOnly}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  )
}
