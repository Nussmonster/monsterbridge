import { useEffect, useState } from 'react'
import { useWallet } from '@txnlab/use-wallet-react'
import { formatMicroUsdc } from '../lib/amounts'
import { bytesToHex } from '../lib/bytes'
import { clientFor, latestTimestamp, readTransferRecord } from '../lib/algod'
import { parseAssetId, localRpcMap } from '../lib/config'
import { transferBoxKey } from '../lib/boxes'
import { vaultSpec, voiSpec } from '../lib/arc56'
import { buildRefundGroup, executeGroup } from '../lib/contracts'
import { decodeTransferRecord, parseRefundAttestationJson, refundDigest, type TransferRecord } from '../lib/refund'
import { getterOrGlobal } from '../lib/status'
import { useAppState } from '../state/AppState'

type RefundSide = 'vault' | 'voi'

export function RefundPanel() {
  const { activeAddress, transactionSigner } = useWallet()
  const { config, vaultAppId, voiAppId, vaultStatus, voiStatus, ensureChain, refreshStatus, setSettingsOpen } =
    useAppState()
  const [side, setSide] = useState<RefundSide>('vault')
  const [nonceInput, setNonceInput] = useState('')
  const [raw, setRaw] = useState('')
  const [record, setRecord] = useState<TransferRecord | null>(null)
  const [errors, setErrors] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)

  const appId = side === 'vault' ? vaultAppId : voiAppId
  const status = side === 'vault' ? vaultStatus : voiStatus
  const chain = side === 'vault' ? 'algorand' : 'voi'
  const spec = side === 'vault' ? vaultSpec : voiSpec
  const assetId =
    side === 'vault'
      ? parseAssetId(config.usdcAssetId)
      : getterOrGlobal(voiStatus, 'get_bridged_asset_id', 'bridged_asset_id') ?? parseAssetId(config.busdcAssetId)

  useEffect(() => {
    setRecord(null)
    setErrors([])
    setMessage(null)
  }, [side, config.environment, vaultAppId, voiAppId])

  const inspect = async () => {
    setMessage(null)
    setErrors([])
    setRecord(null)
    try {
      if (!appId) throw new Error('Configure App IDs / Connect Wallet')
      if (!/^(0|[1-9][0-9]*)$/.test(nonceInput.trim())) throw new Error('nonce must be an unsigned integer')
      const nonce = BigInt(nonceInput.trim())
      const client = clientFor(config.environment, chain, localRpcMap(config))
      const rawRecord = await readTransferRecord(client, appId, transferBoxKey(nonce))
      const decoded = decodeTransferRecord(rawRecord)
      setRecord(decoded)
      const timestamp = await latestTimestamp(client)
      const nextErrors: string[] = []
      if (timestamp <= decoded.deadline) {
        nextErrors.push('transfer deadline has not passed; refund is not yet available')
      }
      if ((getterOrGlobal(status, 'get_paused', 'paused') ?? 0n) !== 0n) {
        nextErrors.push('source contract is paused')
      }
      if ((getterOrGlobal(status, 'get_bootstrapped', 'bootstrapped') ?? 0n) === 0n) {
        nextErrors.push('source contract is not bootstrapped')
      }
      if (raw.trim()) {
        const attestation = parseRefundAttestationJson(raw)
        if (attestation.nonce !== nonce) nextErrors.push('attestation nonce does not match the inspected transfer')
        const threshold = getterOrGlobal(status, 'get_threshold', 'threshold')
        if (threshold !== null && BigInt(attestation.guardianIndices.length) < threshold) {
          nextErrors.push('signature count is below the on-chain threshold')
        }
        const genesis = status?.globals.local_genesis
        const epoch = getterOrGlobal(status, 'get_guardian_epoch', 'guardian_epoch')
        if (genesis instanceof Uint8Array && epoch !== null) {
          refundDigest({
            genesisHash: genesis,
            appId: BigInt(appId),
            guardianEpoch: epoch,
            nonce,
            record: decoded.raw,
          })
        }
      }
      setErrors(nextErrors)
    } catch (error) {
      setErrors([error instanceof Error ? error.message : String(error)])
    }
  }

  const submit = async () => {
    if (!record || errors.length > 0 || !activeAddress || !appId || !assetId) return
    setBusy(true)
    setMessage(null)
    try {
      const attestation = parseRefundAttestationJson(raw)
      await ensureChain(chain)
      const client = clientFor(config.environment, chain, localRpcMap(config))
      const atc = await buildRefundGroup({
        client,
        signer: { sender: activeAddress, signer: transactionSigner },
        appId,
        spec,
        assetId,
        sender: record.sender,
        attestation,
      })
      const result = await executeGroup(client, atc)
      setMessage(`Refund submitted: ${result.txIds.join(', ')}`)
      await refreshStatus()
    } catch (error) {
      setErrors([error instanceof Error ? error.message : String(error)])
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="rounded-2xl border border-[var(--line)] bg-[var(--bg-card)] p-6">
      <div className="mb-4 flex flex-wrap gap-2">
        <button
          className={`rounded-full px-4 py-2 text-sm ${side === 'vault' ? 'bg-[var(--algo)] text-[#04221c]' : 'border border-[var(--line)]'}`}
          onClick={() => setSide('vault')}
          type="button"
        >
          Refund lock on Algorand
        </button>
        <button
          className={`rounded-full px-4 py-2 text-sm ${side === 'voi' ? 'bg-[var(--voi)] text-[#2a1b05]' : 'border border-[var(--line)]'}`}
          onClick={() => setSide('voi')}
          type="button"
        >
          Refund burn on Voi
        </button>
      </div>
      {!appId || !activeAddress ? (
        <p className="mb-4 text-sm text-[var(--muted)]">
          Configure App IDs / Connect Wallet.{' '}
          <button className="text-[var(--algo)]" onClick={() => setSettingsOpen(true)} type="button">
            Open settings
          </button>
        </p>
      ) : null}
      <label className="grid gap-1 text-sm">
        <span className="text-[var(--muted)]">Expired transfer nonce</span>
        <input
          className="rounded-lg border border-[var(--line)] bg-[var(--bg-elev)] px-3 py-2"
          value={nonceInput}
          onChange={(event) => setNonceInput(event.target.value)}
        />
      </label>
      <label className="mt-3 grid gap-1 text-sm">
        <span className="text-[var(--muted)]">Guardian refund attestation JSON</span>
        <textarea
          className="mono min-h-36 rounded-lg border border-[var(--line)] bg-[var(--bg-elev)] px-3 py-2"
          value={raw}
          onChange={(event) => setRaw(event.target.value)}
          placeholder='{"nonce":0,"guardian_indices":"...","signatures":"..."}'
        />
      </label>
      <div className="mt-3">
        <button
          className="rounded-lg border border-[var(--line)] px-3 py-2 text-sm"
          onClick={() => void inspect()}
          type="button"
        >
          Inspect transfer record
        </button>
      </div>
      {record ? (
        <dl className="mt-4 grid gap-2 text-sm">
          {[
            ['sender', record.sender],
            ['recipient', record.recipient],
            ['amount', `${formatMicroUsdc(record.amount)} (${record.amount.toString()} µ)`],
            ['deadline', record.deadline.toString()],
            ['record', bytesToHex(record.raw)],
          ].map(([label, value]) => (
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
      ) : record ? (
        <p className="mt-4 text-sm text-[var(--ok)]">Transfer is expired and ready for a guardian refund attestation.</p>
      ) : null}
      {message ? <p className="mt-3 text-sm text-[var(--ok)]">{message}</p> : null}
      <div className="mt-4">
        <button
          className="rounded-lg bg-[var(--algo)] px-4 py-3 font-medium text-[#04221c] disabled:opacity-40"
          disabled={!record || errors.length > 0 || !raw.trim() || !activeAddress || !appId || busy}
          onClick={() => void submit()}
          type="button"
        >
          {busy ? 'Waiting for wallet…' : 'Submit refund()'}
        </button>
      </div>
    </section>
  )
}
