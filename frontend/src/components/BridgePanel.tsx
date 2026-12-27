import { useEffect, useMemo, useState } from 'react'
import { useWallet } from '@txnlab/use-wallet-react'
import { parseUsdcToMicro, formatMicroUsdc, computeBridgeFee } from '../lib/amounts'
import { validateRecipient } from '../lib/address'
import { assetHolding, clientFor } from '../lib/algod'
import { formatEpochLength, validateBridgePreconditions } from '../lib/caps'
import { parseAssetId, localRpcMap } from '../lib/config'
import { buildBurnGroup, buildLockGroup, buildOptInTxn, executeGroup } from '../lib/contracts'
import { LOCK_BOX_MBR } from '../lib/protocol'
import { checkPairedApps, getterOrGlobal, readIsWalletFlagged } from '../lib/status'
import { vaultSpec, voiSpec } from '../lib/arc56'
import { useAppState } from '../state/AppState'

type Direction = 'onramp' | 'offramp'

export function BridgePanel() {
  const { activeAddress, transactionSigner } = useWallet()
  const {
    config,
    vaultAppId,
    voiAppId,
    vaultStatus,
    voiStatus,
    statusLoading,
    refreshStatus,
    ensureChain,
    setSettingsOpen,
  } = useAppState()
  const [direction, setDirection] = useState<Direction>('onramp')
  const [amount, setAmount] = useState('')
  const [recipient, setRecipient] = useState('')
  const [optedIn, setOptedIn] = useState<boolean | null>(null)
  const [holding, setHolding] = useState<bigint | null>(null)
  const [recipientOptedIn, setRecipientOptedIn] = useState<boolean | null>(null)
  const [recipientFlagged, setRecipientFlagged] = useState<boolean | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const sourceStatus = direction === 'onramp' ? vaultStatus : voiStatus
  const destStatus = direction === 'onramp' ? voiStatus : vaultStatus
  const sourceAppId = direction === 'onramp' ? vaultAppId : voiAppId
  const sourceChain = direction === 'onramp' ? 'algorand' : 'voi'
  const destChain = direction === 'onramp' ? 'voi' : 'algorand'
  const sourceSpec = direction === 'onramp' ? vaultSpec : voiSpec
  const walletFlagged = Boolean(sourceStatus?.walletFlagged || destStatus?.walletFlagged)
  const assetId =
    direction === 'onramp'
      ? parseAssetId(config.usdcAssetId)
      : getterOrGlobal(voiStatus, 'get_bridged_asset_id', 'bridged_asset_id') ?? parseAssetId(config.busdcAssetId)
  const destAssetId =
    direction === 'onramp'
      ? getterOrGlobal(voiStatus, 'get_bridged_asset_id', 'bridged_asset_id') ?? parseAssetId(config.busdcAssetId)
      : parseAssetId(config.usdcAssetId)

  const pairing = checkPairedApps({
    vault: vaultStatus,
    voi: voiStatus,
    vaultAppId,
    voiAppId,
    configuredUsdcAssetId: parseAssetId(config.usdcAssetId),
  })

  const parsedAmount = useMemo(() => {
    try {
      return amount.trim() ? parseUsdcToMicro(amount) : null
    } catch {
      return null
    }
  }, [amount])

  const feeBps = getterOrGlobal(sourceStatus, 'get_fee_bps', 'fee_bps')
  const minFee = getterOrGlobal(sourceStatus, 'get_min_fee', 'min_fee')
  const bridgeFee =
    parsedAmount !== null && feeBps !== null && minFee !== null
      ? computeBridgeFee(parsedAmount, feeBps, minFee)
      : null
  const netAmount =
    parsedAmount !== null && bridgeFee !== null && parsedAmount > bridgeFee ? parsedAmount - bridgeFee : null

  useEffect(() => {
    setRecipient(activeAddress ?? '')
  }, [activeAddress])

  useEffect(() => {
    let cancelled = false
    async function loadHolding() {
      if (!activeAddress || !assetId) {
        setOptedIn(null)
        setHolding(null)
        return
      }
      try {
        const client = clientFor(config.environment, sourceChain, localRpcMap(config))
        const result = await assetHolding(client, activeAddress, assetId)
        if (!cancelled) {
          setOptedIn(result.optedIn)
          setHolding(result.amount)
        }
      } catch {
        if (!cancelled) {
          setOptedIn(null)
          setHolding(null)
        }
      }
    }
    void loadHolding()
    return () => {
      cancelled = true
    }
  }, [activeAddress, assetId, config, sourceChain])

  useEffect(() => {
    let cancelled = false
    async function loadRecipientOptIn() {
      const recipientCheck = validateRecipient(recipient)
      if (!recipientCheck.ok || !destAssetId) {
        setRecipientOptedIn(null)
        return
      }
      try {
        const client = clientFor(config.environment, destChain, localRpcMap(config))
        const result = await assetHolding(client, recipientCheck.address, destAssetId)
        if (!cancelled) setRecipientOptedIn(result.optedIn)
      } catch {
        if (!cancelled) setRecipientOptedIn(null)
      }
    }
    void loadRecipientOptIn()
    return () => {
      cancelled = true
    }
  }, [recipient, destAssetId, destChain, config])

  useEffect(() => {
    let cancelled = false
    async function loadRecipientFlag() {
      const recipientCheck = validateRecipient(recipient)
      if (!recipientCheck.ok || !sourceAppId) {
        setRecipientFlagged(null)
        return
      }
      try {
        const client = clientFor(config.environment, sourceChain, localRpcMap(config))
        const flagged = await readIsWalletFlagged(client, sourceSpec, sourceAppId, recipientCheck.address)
        if (!cancelled) setRecipientFlagged(flagged)
      } catch {
        if (!cancelled) setRecipientFlagged(null)
      }
    }
    void loadRecipientFlag()
    return () => {
      cancelled = true
    }
  }, [recipient, sourceAppId, sourceChain, sourceSpec, config])

  const configureNotice = !vaultAppId || !voiAppId || !activeAddress
  const precheck = (() => {
    if (configureNotice) return 'Configure App IDs / Connect Wallet'
    if (statusLoading || !vaultStatus || !voiStatus) return 'Waiting for live contract status'
    if (!pairing.ok) return pairing.mismatches[0] ?? 'Paired app configuration mismatch'
    if (!parsedAmount) return amount.trim() ? 'Enter a valid 6-decimal USDC amount' : 'Enter an amount'
    const recipientCheck = validateRecipient(recipient)
    if (!recipientCheck.ok) return recipientCheck.error
    if (!sourceStatus) return 'Waiting for live contract status'
    const check = validateBridgePreconditions({
      amount: parsedAmount,
      perTxCap: getterOrGlobal(sourceStatus, 'get_per_tx_cap', 'per_tx_cap') ?? 0n,
      walletHourlyCap: getterOrGlobal(sourceStatus, 'get_wallet_hourly_cap', 'wallet_hourly_cap') ?? 0n,
      paused: (getterOrGlobal(sourceStatus, 'get_paused', 'paused') ?? 1n) !== 0n,
      bootstrapped: (getterOrGlobal(sourceStatus, 'get_bootstrapped', 'bootstrapped') ?? 0n) !== 0n,
      peerAppId: getterOrGlobal(sourceStatus, 'get_peer_app_id', 'peer_app_id') ?? 0n,
      walletFlagged,
      recipientFlagged: recipientFlagged === true,
    })
    if (!check.ok) return check.error
    if (feeBps === null || minFee === null) return 'Waiting for live fee configuration'
    const fee = computeBridgeFee(parsedAmount, feeBps, minFee)
    if (parsedAmount <= fee) return 'Amount must exceed the bridge fee'
    if (optedIn === false) return 'Opt in to the source asset before bridging'
    if (holding !== null && parsedAmount > holding) return 'Amount exceeds wallet asset balance'
    if (recipientOptedIn === false) {
      return `Destination recipient is not opted into ${direction === 'onramp' ? 'Voi bUSDC' : 'Algorand USDC'}`
    }
    return null
  })()

  const submit = async () => {
    setError(null)
    setMessage(null)
    if (precheck || !parsedAmount || !activeAddress || !sourceAppId || !assetId) return
    const recipientCheck = validateRecipient(recipient)
    if (!recipientCheck.ok) return
    setBusy(true)
    try {
      await ensureChain(sourceChain)
      const client = clientFor(config.environment, sourceChain, localRpcMap(config))
      const signer = { sender: activeAddress, signer: transactionSigner }
      const atc =
        direction === 'onramp'
          ? await buildLockGroup({
              client,
              signer,
              vaultAppId: sourceAppId,
              usdcAssetId: assetId,
              amount: parsedAmount,
              voiRecipient: recipientCheck.address,
            })
          : await buildBurnGroup({
              client,
              signer,
              voiAppId: sourceAppId,
              busdcAssetId: assetId,
              amount: parsedAmount,
              algorandRecipient: recipientCheck.address,
            })
      const result = await executeGroup(client, atc)
      const nonce = result.returnValue !== undefined ? String(result.returnValue) : 'n/a'
      setMessage(`Submitted ${direction === 'onramp' ? 'lock' : 'burn'} group ${result.txIds.join(', ')}. Nonce ${nonce}.`)
      await refreshStatus()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const optIn = async () => {
    if (!activeAddress || !assetId) return
    setBusy(true)
    setError(null)
    try {
      await ensureChain(sourceChain)
      const client = clientFor(config.environment, sourceChain, localRpcMap(config))
      const txn = await buildOptInTxn(client, activeAddress, assetId)
      const signed = await transactionSigner([txn], [0])
      const { txid } = await client.sendRawTransaction(signed).do()
      setMessage(`Opt-in submitted: ${txid}`)
      setOptedIn(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="rounded-2xl border border-[var(--line)] bg-[var(--bg-card)] p-6">
      <div className="mb-4 flex flex-wrap gap-2">
        <DirectionButton active={direction === 'onramp'} onClick={() => setDirection('onramp')}>
          Algorand USDC → Voi bUSDC
        </DirectionButton>
        <DirectionButton active={direction === 'offramp'} onClick={() => setDirection('offramp')}>
          Voi bUSDC → Algorand USDC
        </DirectionButton>
      </div>
      {configureNotice ? (
        <EmptyState text="Configure App IDs / Connect Wallet" onConfigure={() => setSettingsOpen(true)} />
      ) : null}
      {!pairing.ok && vaultAppId && voiAppId && !statusLoading && vaultStatus && voiStatus ? (
        <div className="mb-4 rounded-xl border border-[var(--danger)] p-3 text-sm text-[var(--danger)]">
          <p className="font-medium">Paired app mismatch. Lock and Burn are disabled.</p>
          <ul className="mt-2 list-disc pl-5">
            {pairing.mismatches.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <div className="grid gap-4">
        <label className="grid gap-1 text-sm">
          <span className="text-[var(--muted)]">Amount (USDC, 6 decimals)</span>
          <input
            className="rounded-lg border border-[var(--line)] bg-[var(--bg-elev)] px-3 py-3 text-lg"
            inputMode="decimal"
            placeholder="0.000000"
            value={amount}
            onChange={(event) => setAmount(event.target.value)}
          />
          {parsedAmount !== null ? (
            <span className="mono text-xs text-[var(--muted)]">{parsedAmount.toString()} micro-units</span>
          ) : null}
        </label>
        <div className="rounded-xl border border-[var(--line)] p-3 text-sm">
          <div className="flex justify-between gap-4">
            <span className="text-[var(--muted)]">Gross</span>
            <span className="mono">{parsedAmount === null ? '—' : formatMicroUsdc(parsedAmount)}</span>
          </div>
          <div className="mt-2 flex justify-between gap-4">
            <span className="text-[var(--muted)]">Bridge Fee</span>
            <span className="mono">{bridgeFee === null ? '—' : formatMicroUsdc(bridgeFee)}</span>
          </div>
          <div className="mt-2 flex justify-between gap-4">
            <span className="text-[var(--muted)]">Recipient Receives</span>
            <span className="mono">{netAmount === null ? '—' : formatMicroUsdc(netAmount)}</span>
          </div>
        </div>
        <label className="grid gap-1 text-sm">
          <span className="text-[var(--muted)]">
            Recipient on {direction === 'onramp' ? 'Voi' : 'Algorand'}
          </span>
          <input
            className="mono rounded-lg border border-[var(--line)] bg-[var(--bg-elev)] px-3 py-2"
            value={recipient}
            onChange={(event) => setRecipient(event.target.value)}
          />
        </label>
        <div className="rounded-xl border border-[var(--line)] p-3 text-sm text-[var(--muted)]">
          <div>Wallet asset balance: {holding === null ? '—' : formatMicroUsdc(holding)}</div>
          <div>Source opt-in: {optedIn === null ? 'unknown' : optedIn ? 'yes' : 'required'}</div>
          <div>
            Destination recipient opt-in:{' '}
            {recipientOptedIn === null ? 'unknown' : recipientOptedIn ? 'yes' : 'required'}
          </div>
          <div>
            Live per_tx_cap:{' '}
            {sourceStatus
              ? formatMicroUsdc(getterOrGlobal(sourceStatus, 'get_per_tx_cap', 'per_tx_cap') ?? 0n)
              : '—'}
          </div>
          <div>
            Live wallet hourly cap:{' '}
            {sourceStatus
              ? formatMicroUsdc(getterOrGlobal(sourceStatus, 'get_wallet_hourly_cap', 'wallet_hourly_cap') ?? 0n)
              : '—'}
          </div>
          <div>
            Epoch length:{' '}
            {sourceStatus
              ? formatEpochLength(getterOrGlobal(sourceStatus, 'get_epoch_length', 'epoch_length'))
              : '—'}
          </div>
          <div>
            Connected wallet flagged: {walletFlagged ? 'yes' : sourceStatus ? 'no' : '—'}
          </div>
          <div>
            Lock/burn box MBR: {(Number(LOCK_BOX_MBR) / 1_000_000).toFixed(6)}{' '}
            {direction === 'onramp' ? 'ALGO' : 'VOI'} ({LOCK_BOX_MBR.toString()} micro-units)
          </div>
        </div>
        {walletFlagged ? (
          <p className="text-sm text-[var(--danger)]">
            The connected wallet is flagged. Lock and Burn are disabled until a guardian quorum unflags it.
          </p>
        ) : null}
        {recipientFlagged ? (
          <p className="text-sm text-[var(--danger)]">
            The destination recipient is flagged and cannot receive a lock or burn.
          </p>
        ) : null}
        {recipientOptedIn === false ? (
          <p className="text-sm text-[var(--danger)]">
            The destination recipient is not opted into {direction === 'onramp' ? 'bUSDC on Voi' : 'USDC on Algorand'}.
            Mint or release will fail until that account opts in, and the transfer can stall until refund.
          </p>
        ) : null}
        {optedIn === false ? (
          <button
            className="rounded-lg border border-[var(--voi)] px-4 py-2 text-sm text-[var(--voi)]"
            disabled={busy}
            onClick={() => void optIn()}
            type="button"
          >
            Opt in to {direction === 'onramp' ? 'USDC' : 'bUSDC'}
          </button>
        ) : null}
        {precheck && precheck !== 'Configure App IDs / Connect Wallet' ? (
          <p className="text-sm text-[var(--voi)]">{precheck}</p>
        ) : null}
        {error ? <p className="text-sm text-[var(--danger)]">{error}</p> : null}
        {message ? <p className="text-sm text-[var(--ok)]">{message}</p> : null}
        <button
          className="rounded-lg bg-[var(--algo)] px-4 py-3 font-medium text-[#04221c] disabled:opacity-40"
          disabled={Boolean(precheck) || busy}
          onClick={() => void submit()}
          type="button"
        >
          {busy ? 'Waiting for wallet…' : direction === 'onramp' ? 'Lock USDC' : 'Burn bUSDC'}
        </button>
      </div>
    </section>
  )
}

function DirectionButton({
  active,
  onClick,
  children,
}: {
  active: boolean
  onClick: () => void
  children: string
}) {
  return (
    <button
      className={`rounded-full px-4 py-2 text-sm ${active ? 'bg-[var(--algo)] text-[#04221c]' : 'border border-[var(--line)]'}`}
      onClick={onClick}
      type="button"
    >
      {children}
    </button>
  )
}

function EmptyState({ text, onConfigure }: { text: string; onConfigure: () => void }) {
  return (
    <div className="mb-4 rounded-xl border border-dashed border-[var(--line)] p-4 text-sm text-[var(--muted)]">
      {text}
      <button className="ml-3 text-[var(--algo)]" onClick={onConfigure} type="button">
        Open settings
      </button>
    </div>
  )
}
