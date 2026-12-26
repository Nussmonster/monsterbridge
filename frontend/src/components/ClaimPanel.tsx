import { useEffect, useMemo, useState } from 'react'
import { useWallet } from '@txnlab/use-wallet-react'
import { formatMicroUsdc } from '../lib/amounts'
import { bytesToBase64, bytesToHex } from '../lib/bytes'
import { clientFor, genesisHashBytes, latestTimestamp } from '../lib/algod'
import { parseAssetId, localRpcMap } from '../lib/config'
import {
  inspectAttestation,
  parseAttestationJson,
  validateAttestation,
  type AttestationInspection,
} from '../lib/attestation'
import { buildMintGroup, buildReleaseGroup, executeGroup } from '../lib/contracts'
import { validateClaimPreconditions } from '../lib/caps'
import { getterOrGlobal, readIsWalletFlagged } from '../lib/status'
import { vaultSpec, voiSpec } from '../lib/arc56'
import { useAppState } from '../state/AppState'

type ClaimKind = 'mint' | 'release'

export function ClaimPanel() {
  const { activeAddress, transactionSigner } = useWallet()
  const { config, vaultAppId, voiAppId, vaultStatus, voiStatus, ensureChain, refreshStatus, setSettingsOpen } =
    useAppState()
  const [kind, setKind] = useState<ClaimKind>('mint')
  const [raw, setRaw] = useState('')
  const [inspection, setInspection] = useState<AttestationInspection | null>(null)
  const [errors, setErrors] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)

  const destStatus = kind === 'mint' ? voiStatus : vaultStatus
  const destAppId = kind === 'mint' ? voiAppId : vaultAppId
  const destChain = kind === 'mint' ? 'voi' : 'algorand'
  const sourceAppId = kind === 'mint' ? vaultAppId : voiAppId

  const busdc =
    getterOrGlobal(voiStatus, 'get_bridged_asset_id', 'bridged_asset_id') ?? parseAssetId(config.busdcAssetId)
  const usdc = parseAssetId(config.usdcAssetId)

  useEffect(() => {
    setInspection(null)
    setErrors([])
    setMessage(null)
    if (raw.trim()) {
      void inspect(raw)
    }
    // Re-run or clear whenever claim direction, network, or App IDs change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind, config.environment, vaultAppId, voiAppId, config.usdcAssetId, config.busdcAssetId])

  const inspect = async (text: string) => {
    setMessage(null)
    try {
      const payload = parseAttestationJson(text)
      const inspected = inspectAttestation(payload)
      setInspection(inspected)
      const client = clientFor(config.environment, destChain, localRpcMap(config))
      const sourceClient = clientFor(config.environment, kind === 'mint' ? 'algorand' : 'voi', localRpcMap(config))
      const [dstChain, srcChain, timestamp] = await Promise.all([
        genesisHashBytes(client),
        genesisHashBytes(sourceClient),
        latestTimestamp(client),
      ])
      const validation = validateAttestation(payload, {
        expectedSrcAppId: sourceAppId ? BigInt(sourceAppId) : undefined,
        expectedDstAppId: destAppId ? BigInt(destAppId) : undefined,
        expectedAssetId: usdc ?? undefined,
        expectedGuardianEpoch: getterOrGlobal(destStatus, 'get_guardian_epoch', 'guardian_epoch') ?? undefined,
        expectedSrcChain: srcChain,
        expectedDstChain: dstChain,
        currentTimestamp: timestamp,
        threshold: getterOrGlobal(destStatus, 'get_threshold', 'threshold') ?? undefined,
        guardianCount: getterOrGlobal(destStatus, 'get_guardian_count', 'guardian_count') ?? undefined,
        perTxCap: getterOrGlobal(destStatus, 'get_per_tx_cap', 'per_tx_cap') ?? undefined,
      })
      if (!destAppId) validation.push('Configure App IDs / Connect Wallet')
      validation.push(
        ...validateClaimPreconditions({
          amount: payload.amount,
          perTxCap: 0n,
          epochCap: getterOrGlobal(destStatus, 'get_epoch_cap', 'epoch_cap') ?? undefined,
          walletHourlyCap: getterOrGlobal(destStatus, 'get_wallet_hourly_cap', 'wallet_hourly_cap') ?? undefined,
          paused: (getterOrGlobal(destStatus, 'get_paused', 'paused') ?? 0n) !== 0n,
          bootstrapped: (getterOrGlobal(destStatus, 'get_bootstrapped', 'bootstrapped') ?? 0n) !== 0n,
          activeWalletFlagged: Boolean(destStatus?.walletFlagged),
        }),
      )
      if (destAppId) {
        try {
          const recipientFlagged = await readIsWalletFlagged(
            client,
            kind === 'mint' ? voiSpec : vaultSpec,
            destAppId,
            payload.recipient,
          )
          if (recipientFlagged) validation.push('claim recipient is flagged and cannot receive mint or release')
        } catch (flagError) {
          validation.push(flagError instanceof Error ? flagError.message : String(flagError))
        }
      }
      setErrors(validation)
    } catch (error) {
      setInspection(null)
      setErrors([error instanceof Error ? error.message : String(error)])
    }
  }

  const submit = async () => {
    if (!inspection || errors.length > 0 || !activeAddress || !destAppId) return
    setBusy(true)
    setMessage(null)
    try {
      await ensureChain(destChain)
      const client = clientFor(config.environment, destChain, localRpcMap(config))
      const signer = { sender: activeAddress, signer: transactionSigner }
      const atc =
        kind === 'mint'
          ? await buildMintGroup({
              client,
              signer,
              voiAppId: destAppId,
              busdcAssetId: busdc ?? 0n,
              payload: inspection,
            })
          : await buildReleaseGroup({
              client,
              signer,
              vaultAppId: destAppId,
              usdcAssetId: usdc ?? 0n,
              payload: inspection,
            })
      if ((kind === 'mint' && !busdc) || (kind === 'release' && !usdc)) {
        throw new Error('destination asset id is not configured')
      }
      const result = await executeGroup(client, atc)
      setMessage(`Claim submitted: ${result.txIds.join(', ')}`)
      await refreshStatus()
    } catch (error) {
      setErrors([error instanceof Error ? error.message : String(error)])
    } finally {
      setBusy(false)
    }
  }

  const fields = useMemo(() => {
    if (!inspection) return []
    return [
      ['source chain', bytesToBase64(inspection.srcChain)],
      ['destination chain', bytesToBase64(inspection.dstChain)],
      ['source app id', inspection.srcAppId.toString()],
      ['destination app id', inspection.dstAppId.toString()],
      ['guardian epoch', inspection.guardianEpoch.toString()],
      ['nonce', inspection.nonce.toString()],
      ['asset id', inspection.assetId.toString()],
      ['recipient', inspection.recipient],
      ['amount', `${formatMicroUsdc(inspection.amount)} (${inspection.amount.toString()} µ)`],
      ['deadline', inspection.deadline.toString()],
      ['guardian indices', inspection.guardianIndexList.join(', ') || '—'],
      ['signature count', String(inspection.signatureCount)],
      ['digest', bytesToHex(inspection.digest)],
    ] as Array<[string, string]>
  }, [inspection])

  return (
    <section className="rounded-2xl border border-[var(--line)] bg-[var(--bg-card)] p-6">
      <div className="mb-4 flex flex-wrap gap-2">
        <button
          className={`rounded-full px-4 py-2 text-sm ${kind === 'mint' ? 'bg-[var(--voi)] text-[#2a1b05]' : 'border border-[var(--line)]'}`}
          onClick={() => setKind('mint')}
          type="button"
        >
          Mint on Voi
        </button>
        <button
          className={`rounded-full px-4 py-2 text-sm ${kind === 'release' ? 'bg-[var(--algo)] text-[#04221c]' : 'border border-[var(--line)]'}`}
          onClick={() => setKind('release')}
          type="button"
        >
          Release on Algorand
        </button>
      </div>
      {!destAppId || !activeAddress ? (
        <p className="mb-4 text-sm text-[var(--muted)]">
          Configure App IDs / Connect Wallet.{' '}
          <button className="text-[var(--algo)]" onClick={() => setSettingsOpen(true)} type="button">
            Open settings
          </button>
        </p>
      ) : null}
      <label className="grid gap-1 text-sm">
        <span className="text-[var(--muted)]">Guardian attestation JSON</span>
        <textarea
          className="mono min-h-48 rounded-lg border border-[var(--line)] bg-[var(--bg-elev)] px-3 py-2"
          value={raw}
          onChange={(event) => setRaw(event.target.value)}
          placeholder='{"src_chain":"...","dst_chain":"...","src_app_id":1,"dst_app_id":2,"guardian_epoch":1,"nonce":0,"asset_id":10458941,"recipient":"...","amount":"500000","deadline":1,"guardian_indices":"...","signatures":"..."}'
        />
      </label>
      <div className="mt-3 flex flex-wrap gap-2">
        <label className="rounded-lg border border-[var(--line)] px-3 py-2 text-sm">
          Upload JSON
          <input
            className="hidden"
            type="file"
            accept="application/json,.json"
            onChange={(event) => {
              const file = event.target.files?.[0]
              if (!file) return
              void file.text().then((text) => {
                setRaw(text)
                void inspect(text)
              })
            }}
          />
        </label>
        <button
          className="rounded-lg border border-[var(--line)] px-3 py-2 text-sm"
          onClick={() => void inspect(raw)}
          type="button"
        >
          Inspect attestation
        </button>
      </div>
      {fields.length > 0 ? (
        <dl className="mt-4 grid gap-2 text-sm">
          {fields.map(([label, value]) => (
            <div key={label} className="grid gap-1 border-b border-[var(--line)] pb-2 md:grid-cols-[180px_1fr]">
              <dt className="text-[var(--muted)]">{label}</dt>
              <dd className="mono break-all">{value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {errors.length > 0 ? (
        <ul className="mt-4 list-disc pl-5 text-sm text-[var(--danger)]">
          {errors.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      ) : inspection ? (
        <p className="mt-4 text-sm text-[var(--ok)]">Client-side checks passed against live contract expectations.</p>
      ) : null}
      {message ? <p className="mt-3 text-sm text-[var(--ok)]">{message}</p> : null}
      <button
        className="mt-4 rounded-lg bg-[var(--algo)] px-4 py-3 font-medium text-[#04221c] disabled:opacity-40"
        disabled={!inspection || errors.length > 0 || !activeAddress || !destAppId || busy || Boolean(destStatus?.walletFlagged)}
        onClick={() => void submit()}
        type="button"
      >
        {busy ? 'Waiting for wallet…' : kind === 'mint' ? 'Submit mint()' : 'Submit release()'}
      </button>
    </section>
  )
}
