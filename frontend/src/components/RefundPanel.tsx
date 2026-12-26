import { useEffect, useState } from 'react'
import { useWallet } from '@txnlab/use-wallet-react'
import { formatMicroUsdc } from '../lib/amounts'
import { bytesToHex } from '../lib/bytes'
import { clientFor, latestTimestamp, readTransferRecord } from '../lib/algod'
import { parseAssetId, localRpcMap } from '../lib/config'
import { transferBoxKey } from '../lib/boxes'
import { vaultSpec, voiSpec } from '../lib/arc56'
import { buildRefundGroup, executeGroup } from '../lib/contracts'
import {
  decodeTransferRecord,
  parseRefundAttestationJson,
  refundDigest,
  resolveRefundRecipient,
  validateRefundReadiness,
  type TransferRecord,
} from '../lib/refund'
import { getterOrGlobal, globalUint, readIsWalletFlagged } from '../lib/status'
import { ZERO_ADDRESS } from '../lib/protocol'
import { isValidAvmAddress } from '../lib/address'
import { useAppState } from '../state/AppState'

type RefundSide = 'vault' | 'voi'

export function RefundPanel() {
  const { activeAddress, transactionSigner } = useWallet()
  const { config, vaultAppId, voiAppId, vaultStatus, voiStatus, ensureChain, refreshStatus, setSettingsOpen } =
    useAppState()
  const [side, setSide] = useState<RefundSide>('vault')
  const [nonceInput, setNonceInput] = useState('')
  const [refundToInput, setRefundToInput] = useState('')
  const [raw, setRaw] = useState('')
  const [record, setRecord] = useState<TransferRecord | null>(null)
  const [errors, setErrors] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [pausedNotice, setPausedNotice] = useState<string | null>(null)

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
    setPausedNotice(null)
  }, [side, config.environment, vaultAppId, voiAppId])

  const inspect = async () => {
    setMessage(null)
    setErrors([])
    setRecord(null)
    setPausedNotice(null)
    try {
      if (!appId) throw new Error('Configure App IDs / Connect Wallet')
      if (!/^(0|[1-9][0-9]*)$/.test(nonceInput.trim())) throw new Error('nonce must be an unsigned integer')
      const nonce = BigInt(nonceInput.trim())
      const client = clientFor(config.environment, chain, localRpcMap(config))
      const rawRecord = await readTransferRecord(client, appId, transferBoxKey(nonce))
      const decoded = decodeTransferRecord(rawRecord)
      setRecord(decoded)
      const timestamp = await latestTimestamp(client)
      const paused = (getterOrGlobal(status, 'get_paused', 'paused') ?? 0n) !== 0n
      if (paused) {
        setPausedNotice(
          'Source contract is paused. Refunds remain available while paused if the contract is bootstrapped, the wallets are unflagged, and the vault is backed.',
        )
      }
      const attestation = raw.trim() ? parseRefundAttestationJson(raw) : null
      const requested = refundToInput.trim() || attestation?.refundTo || null
      if (requested && requested !== ZERO_ADDRESS && !isValidAvmAddress(requested)) {
        throw new Error('refund_to is not a valid Algorand/Voi address')
      }
      const payout = resolveRefundRecipient(decoded.sender, requested)
      const [senderFlagged, recipientFlagged] = await Promise.all([
        readIsWalletFlagged(client, spec, appId, decoded.sender),
        payout === decoded.sender
          ? Promise.resolve(false)
          : readIsWalletFlagged(client, spec, appId, payout),
      ])
      const nextErrors = validateRefundReadiness({
        deadline: decoded.deadline,
        currentTimestamp: timestamp,
        paused,
        bootstrapped: (getterOrGlobal(status, 'get_bootstrapped', 'bootstrapped') ?? 0n) !== 0n,
        senderFlagged,
        recipientFlagged,
        activeWalletFlagged: Boolean(status?.walletFlagged),
      })
      if (attestation) {
        if (attestation.nonce !== nonce) nextErrors.push('attestation nonce does not match the inspected transfer')
        if (attestation.refundTo && resolveRefundRecipient(decoded.sender, attestation.refundTo) !== payout) {
          nextErrors.push('attestation refund_to does not match the selected payout address')
        }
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
            refundTo: payout,
          })
        }
      }
      setErrors([...new Set(nextErrors)])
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
      const requested = refundToInput.trim() || attestation.refundTo
      const atc = await buildRefundGroup({
        client,
        signer: { sender: activeAddress, signer: transactionSigner },
        appId,
        spec,
        assetId,
        sender: record.sender,
        refundTo: requested,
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

  const payoutPreview = record
    ? resolveRefundRecipient(record.sender, refundToInput.trim() || null)
    : null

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
      <p className="mb-4 text-sm text-[var(--muted)]">
        Refunds use refund(uint64,address,byte[],byte[]). Leave refund_to empty, zero, or equal to the original
        sender to pay the sender. A different fallback must be attested by the guardian quorum. Refunds stay
        available while the bridge is paused. Refund outflow uses a separate hourly bucket from mint and release.
      </p>
      {status ? (
        <p className="mb-4 text-sm text-[var(--muted)]">
          Live refund bucket used: {formatMicroUsdc(globalUint(status, 'refund_epoch_outflow') ?? 0n)} · hourly cap{' '}
          {formatMicroUsdc(getterOrGlobal(status, 'get_epoch_cap', 'epoch_cap') ?? 0n)} · epoch length{' '}
          {(getterOrGlobal(status, 'get_epoch_length', 'epoch_length') ?? 0n).toString()} seconds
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
        <span className="text-[var(--muted)]">Optional refund_to fallback address</span>
        <input
          className="mono rounded-lg border border-[var(--line)] bg-[var(--bg-elev)] px-3 py-2"
          value={refundToInput}
          onChange={(event) => setRefundToInput(event.target.value)}
          placeholder="Defaults to the original sender"
        />
      </label>
      <label className="mt-3 grid gap-1 text-sm">
        <span className="text-[var(--muted)]">Guardian refund attestation JSON</span>
        <textarea
          className="mono min-h-36 rounded-lg border border-[var(--line)] bg-[var(--bg-elev)] px-3 py-2"
          value={raw}
          onChange={(event) => setRaw(event.target.value)}
          placeholder='{"nonce":0,"refund_to":"...","guardian_indices":"...","signatures":"..."}'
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
            ['payout', payoutPreview ?? record.sender],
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
      {pausedNotice ? <p className="mt-4 text-sm text-[var(--voi)]">{pausedNotice}</p> : null}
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
          disabled={
            !record ||
            errors.length > 0 ||
            !raw.trim() ||
            !activeAddress ||
            !appId ||
            busy ||
            Boolean(status?.walletFlagged)
          }
          onClick={() => void submit()}
          type="button"
        >
          {busy ? 'Waiting for wallet…' : 'Submit refund()'}
        </button>
      </div>
    </section>
  )
}
