import algosdk from 'algosdk'
import { getAbiMethod, vaultSpec, voiSpec } from './arc56'
import { vaultClaimBoxes, voiClaimBoxes } from './boxes'
import { transferDigest, type AttestationPayload } from './attestation'
import { CLAIM_APP_FEE, CLAIM_BOX_MBR } from './protocol'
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

export async function buildLockGroup(args: {
  client: algosdk.Algodv2
  signer: SignerBundle
  vaultAppId: number
  usdcAssetId: bigint
  amount: bigint
  voiRecipient: string
}): Promise<algosdk.AtomicTransactionComposer> {
  const suggestedParams = await args.client.getTransactionParams().do()
  const method = getAbiMethod(vaultSpec, 'lock')
  const deposit = algosdk.makeAssetTransferTxnWithSuggestedParamsFromObject({
    sender: args.signer.sender,
    receiver: appAddress(args.vaultAppId),
    amount: asSafeNumber(args.amount, 'amount'),
    assetIndex: asSafeNumber(args.usdcAssetId, 'usdc asset id'),
    suggestedParams,
  })
  const atc = new algosdk.AtomicTransactionComposer()
  atc.addMethodCall({
    appID: args.vaultAppId,
    method,
    methodArgs: [{ txn: deposit, signer: args.signer.signer }, args.voiRecipient],
    sender: args.signer.sender,
    signer: args.signer.signer,
    suggestedParams: withFee(suggestedParams, 2_000),
    appForeignAssets: [asSafeNumber(args.usdcAssetId, 'usdc asset id')],
    appAccounts: [args.voiRecipient],
  })
  return atc
}

export async function buildBurnGroup(args: {
  client: algosdk.Algodv2
  signer: SignerBundle
  voiAppId: number
  busdcAssetId: bigint
  amount: bigint
  algorandRecipient: string
}): Promise<algosdk.AtomicTransactionComposer> {
  const suggestedParams = await args.client.getTransactionParams().do()
  const method = getAbiMethod(voiSpec, 'burn')
  const deposit = algosdk.makeAssetTransferTxnWithSuggestedParamsFromObject({
    sender: args.signer.sender,
    receiver: appAddress(args.voiAppId),
    amount: asSafeNumber(args.amount, 'amount'),
    assetIndex: asSafeNumber(args.busdcAssetId, 'bridged asset id'),
    suggestedParams,
  })
  const atc = new algosdk.AtomicTransactionComposer()
  atc.addMethodCall({
    appID: args.voiAppId,
    method,
    methodArgs: [{ txn: deposit, signer: args.signer.signer }, args.algorandRecipient],
    sender: args.signer.sender,
    signer: args.signer.signer,
    suggestedParams: withFee(suggestedParams, 2_000),
    appForeignAssets: [asSafeNumber(args.busdcAssetId, 'bridged asset id')],
    appAccounts: [args.algorandRecipient],
  })
  return atc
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
    amount: CLAIM_BOX_MBR,
    suggestedParams,
  })
  const boxes =
    args.specMethod === 'mint'
      ? voiClaimBoxes(args.appId, digest, args.payload.srcAppId, args.payload.nonce)
      : vaultClaimBoxes(args.appId, digest, args.payload.srcAppId, args.payload.nonce)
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
      asSafeNumber(args.payload.expiryRound, 'expiry_round'),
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
