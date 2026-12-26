import algosdk from 'algosdk'
import { decodeGlobalState, getAbiMethod, vaultSpec, voiSpec, type Arc56Spec } from './arc56'
import {
  lockBoxRefs,
  refundBoxRefs,
  vaultClaimBoxes,
  voiClaimBoxes,
} from './boxes'
import { resolveRefundRecipient, type RefundAttestation } from './refund'
import { transferDigest, type AttestationPayload } from './attestation'
import { CLAIM_APP_FEE, CLAIM_WITH_WALLET_MBR, LOCK_BOX_MBR, ZERO_ADDRESS } from './protocol'
import { asSafeNumber } from './bytes'

export type SignerBundle = {
  sender: string
  signer: algosdk.TransactionSigner
}

function appAddress(appId: number): string {
  return algosdk.getApplicationAddress(appId).toString()
}

function withFee(params: algosdk.SuggestedParams, fee: number): algosdk.SuggestedParams {
  return { ...params, flatFee: true, fee }
}

export async function readOutboundNonce(
  client: algosdk.Algodv2,
  spec: Arc56Spec,
  appId: number,
): Promise<bigint> {
  const info = await client.getApplicationByID(appId).do()
  const globals = decodeGlobalState(spec, info.params?.globalState ?? [])
  const nonce = globals.outbound_nonce
  if (typeof nonce !== 'bigint') {
    throw new Error(`${spec.name} outbound_nonce is not available`)
  }
  return nonce
}

export async function buildOptInTxn(
  client: algosdk.Algodv2,
  sender: string,
  assetId: bigint,
): Promise<algosdk.Transaction> {
  const suggestedParams = await client.getTransactionParams().do()
  return algosdk.makeAssetTransferTxnWithSuggestedParamsFromObject({
    sender,
    receiver: sender,
    amount: 0,
    assetIndex: asSafeNumber(assetId, 'asset id'),
    suggestedParams,
  })
}

async function buildOutboundGroup(args: {
  client: algosdk.Algodv2
  signer: SignerBundle
  appId: number
  spec: typeof vaultSpec
  methodName: 'lock' | 'burn'
  assetId: bigint
  amount: bigint
  recipient: string
}): Promise<algosdk.AtomicTransactionComposer> {
  const suggestedParams = await args.client.getTransactionParams().do()
  const method = getAbiMethod(args.spec, args.methodName)
  const nonce = await readOutboundNonce(args.client, args.spec, args.appId)
  const payment = algosdk.makePaymentTxnWithSuggestedParamsFromObject({
    sender: args.signer.sender,
    receiver: appAddress(args.appId),
    amount: LOCK_BOX_MBR,
    suggestedParams,
  })
  const deposit = algosdk.makeAssetTransferTxnWithSuggestedParamsFromObject({
    sender: args.signer.sender,
    receiver: appAddress(args.appId),
    amount: asSafeNumber(args.amount, 'amount'),
    assetIndex: asSafeNumber(args.assetId, 'asset id'),
    suggestedParams,
  })
  const atc = new algosdk.AtomicTransactionComposer()
  atc.addMethodCall({
    appID: args.appId,
    method,
    methodArgs: [
      { txn: payment, signer: args.signer.signer },
      { txn: deposit, signer: args.signer.signer },
      args.recipient,
    ],
    sender: args.signer.sender,
    signer: args.signer.signer,
    suggestedParams: withFee(suggestedParams, 2_000),
    boxes: lockBoxRefs(args.appId, nonce, args.signer.sender, args.recipient),
    appForeignAssets: [asSafeNumber(args.assetId, 'asset id')],
    appAccounts: args.recipient === args.signer.sender ? [args.recipient] : [args.signer.sender, args.recipient],
  })
  return atc
}

export async function buildLockGroup(args: {
  client: algosdk.Algodv2
  signer: SignerBundle
  vaultAppId: number
  usdcAssetId: bigint
  amount: bigint
  voiRecipient: string
}): Promise<algosdk.AtomicTransactionComposer> {
  return buildOutboundGroup({
    client: args.client,
    signer: args.signer,
    appId: args.vaultAppId,
    spec: vaultSpec,
    methodName: 'lock',
    assetId: args.usdcAssetId,
    amount: args.amount,
    recipient: args.voiRecipient,
  })
}

export async function buildBurnGroup(args: {
  client: algosdk.Algodv2
  signer: SignerBundle
  voiAppId: number
  busdcAssetId: bigint
  amount: bigint
  algorandRecipient: string
}): Promise<algosdk.AtomicTransactionComposer> {
  return buildOutboundGroup({
    client: args.client,
    signer: args.signer,
    appId: args.voiAppId,
    spec: voiSpec,
    methodName: 'burn',
    assetId: args.busdcAssetId,
    amount: args.amount,
    recipient: args.algorandRecipient,
  })
}

async function buildClaimGroup(args: {
  client: algosdk.Algodv2
  signer: SignerBundle
  appId: number
  specMethod: 'mint' | 'release'
  payload: AttestationPayload
  foreignAssetId: bigint
}): Promise<algosdk.AtomicTransactionComposer> {
  const suggestedParams = await args.client.getTransactionParams().do()
  const spec = args.specMethod === 'mint' ? voiSpec : vaultSpec
  const method = getAbiMethod(spec, args.specMethod)
  const digest = transferDigest(args.payload)
  const payment = algosdk.makePaymentTxnWithSuggestedParamsFromObject({
    sender: args.signer.sender,
    receiver: appAddress(args.appId),
    amount: CLAIM_WITH_WALLET_MBR,
    suggestedParams,
  })
  const boxes =
    args.specMethod === 'mint'
      ? voiClaimBoxes(args.appId, digest, args.payload.srcAppId, args.payload.nonce, args.payload.recipient)
      : vaultClaimBoxes(args.appId, digest, args.payload.srcAppId, args.payload.nonce, args.payload.recipient)
  const atc = new algosdk.AtomicTransactionComposer()
  atc.addMethodCall({
    appID: args.appId,
    method,
    methodArgs: [
      { txn: payment, signer: args.signer.signer },
      asSafeNumber(args.payload.srcAppId, 'src_app_id'),
      asSafeNumber(args.payload.nonce, 'nonce'),
      args.payload.recipient,
      asSafeNumber(args.payload.amount, 'amount'),
      asSafeNumber(args.payload.deadline, 'deadline'),
      args.payload.guardianIndices,
      args.payload.signatures,
    ],
    sender: args.signer.sender,
    signer: args.signer.signer,
    suggestedParams: withFee(suggestedParams, CLAIM_APP_FEE),
    boxes,
    appForeignAssets: [asSafeNumber(args.foreignAssetId, 'foreign asset id')],
    appAccounts: [args.payload.recipient],
  })
  return atc
}

export async function buildMintGroup(args: {
  client: algosdk.Algodv2
  signer: SignerBundle
  voiAppId: number
  busdcAssetId: bigint
  payload: AttestationPayload
}): Promise<algosdk.AtomicTransactionComposer> {
  return buildClaimGroup({
    client: args.client,
    signer: args.signer,
    appId: args.voiAppId,
    specMethod: 'mint',
    payload: args.payload,
    foreignAssetId: args.busdcAssetId,
  })
}

export async function buildReleaseGroup(args: {
  client: algosdk.Algodv2
  signer: SignerBundle
  vaultAppId: number
  usdcAssetId: bigint
  payload: AttestationPayload
}): Promise<algosdk.AtomicTransactionComposer> {
  return buildClaimGroup({
    client: args.client,
    signer: args.signer,
    appId: args.vaultAppId,
    specMethod: 'release',
    payload: args.payload,
    foreignAssetId: args.usdcAssetId,
  })
}

export async function buildRefundGroup(args: {
  client: algosdk.Algodv2
  signer: SignerBundle
  appId: number
  spec: typeof vaultSpec
  assetId: bigint
  sender: string
  refundTo?: string | null
  attestation: RefundAttestation
}): Promise<algosdk.AtomicTransactionComposer> {
  const suggestedParams = await args.client.getTransactionParams().do()
  const method = getAbiMethod(args.spec, 'refund')
  const requested = args.refundTo ?? args.attestation.refundTo
  const payout = resolveRefundRecipient(args.sender, requested)
  const refundArg = requested && requested !== '' ? requested : ZERO_ADDRESS
  const accounts = payout === args.sender ? [args.sender] : [args.sender, payout]
  const atc = new algosdk.AtomicTransactionComposer()
  atc.addMethodCall({
    appID: args.appId,
    method,
    methodArgs: [
      asSafeNumber(args.attestation.nonce, 'nonce'),
      refundArg === args.sender ? args.sender : refundArg,
      args.attestation.guardianIndices,
      args.attestation.signatures,
    ],
    sender: args.signer.sender,
    signer: args.signer.signer,
    suggestedParams: withFee(suggestedParams, CLAIM_APP_FEE),
    boxes: refundBoxRefs(args.spec, args.appId, args.attestation.nonce, args.sender, payout),
    appForeignAssets: [asSafeNumber(args.assetId, 'asset id')],
    appAccounts: accounts,
  })
  return atc
}

export async function executeGroup(
  client: algosdk.Algodv2,
  atc: algosdk.AtomicTransactionComposer,
): Promise<{ txIds: string[]; returnValue?: unknown }> {
  const result = await atc.execute(client, 8)
  return {
    txIds: result.txIDs,
    returnValue: result.methodResults[0]?.returnValue,
  }
}
