import algosdk from 'algosdk'
import { concatBytes, u64be } from './bytes'
import { namedBoxKey, vaultSpec, voiSpec, type Arc56Spec } from './arc56'
import {
  FLAG_PREFIX,
  NONCE_PREFIX,
  NULLIFIER_PREFIX,
  TRANSFER_PREFIX,
  WALLET_BUCKET_PREFIX,
} from './protocol'

function addressBytes(address: string): Uint8Array {
  return algosdk.decodeAddress(address).publicKey
}

export function guardianBoxRef(spec: Arc56Spec, appId: number): algosdk.BoxReference {
  return { appIndex: appId, name: namedBoxKey(spec, 'guardians') }
}

export function transferBoxKey(nonce: bigint): Uint8Array {
  return concatBytes(TRANSFER_PREFIX, u64be(nonce))
}

export function transferBoxRef(appId: number, nonce: bigint): algosdk.BoxReference {
  return { appIndex: appId, name: transferBoxKey(nonce) }
}

export function walletBucketBoxKey(address: string): Uint8Array {
  return concatBytes(WALLET_BUCKET_PREFIX, addressBytes(address))
}

export function flagBoxKey(address: string): Uint8Array {
  return concatBytes(FLAG_PREFIX, addressBytes(address))
}

export function walletBucketBoxRef(appId: number, address: string): algosdk.BoxReference {
  return { appIndex: appId, name: walletBucketBoxKey(address) }
}

export function flagBoxRef(appId: number, address: string): algosdk.BoxReference {
  return { appIndex: appId, name: flagBoxKey(address) }
}

/** Wallet hourly bucket `W || wallet` and flag record `F || wallet`. */
export function walletBoxRefs(appId: number, address: string): algosdk.BoxReference[] {
  return [walletBucketBoxRef(appId, address), flagBoxRef(appId, address)]
}

export function uniqueBoxRefs(boxes: algosdk.BoxReference[]): algosdk.BoxReference[] {
  const seen = new Set<string>()
  const unique: algosdk.BoxReference[] = []
  for (const box of boxes) {
    const name = box.name instanceof Uint8Array ? box.name : new Uint8Array()
    const key = `${box.appIndex ?? 0}:${Array.from(name).join(',')}`
    if (seen.has(key)) continue
    seen.add(key)
    unique.push(box)
  }
  return unique
}

export function lockBoxRefs(
  appId: number,
  nonce: bigint,
  sender: string,
  recipient: string,
): algosdk.BoxReference[] {
  const boxes = [transferBoxRef(appId, nonce), ...walletBoxRefs(appId, sender)]
  if (recipient !== sender) boxes.push(...walletBoxRefs(appId, recipient))
  return uniqueBoxRefs(boxes)
}

export function claimBoxRefs(
  spec: Arc56Spec,
  appId: number,
  digest: Uint8Array,
  srcAppId: bigint,
  nonce: bigint,
  recipient?: string,
): algosdk.BoxReference[] {
  if (digest.length !== 32) {
    throw new Error('claim digest must be 32 bytes')
  }
  const boxes: algosdk.BoxReference[] = [
    guardianBoxRef(spec, appId),
    { appIndex: appId, name: concatBytes(NULLIFIER_PREFIX, digest) },
    { appIndex: appId, name: concatBytes(NONCE_PREFIX, u64be(srcAppId), u64be(nonce)) },
  ]
  if (recipient) boxes.push(...walletBoxRefs(appId, recipient))
  return uniqueBoxRefs(boxes)
}

export function refundBoxRefs(
  spec: Arc56Spec,
  appId: number,
  nonce: bigint,
  sender: string,
  recipient: string,
): algosdk.BoxReference[] {
  const boxes = [
    guardianBoxRef(spec, appId),
    transferBoxRef(appId, nonce),
    ...walletBoxRefs(appId, sender),
  ]
  if (recipient !== sender) boxes.push(...walletBoxRefs(appId, recipient))
  return uniqueBoxRefs(boxes)
}

export function vaultClaimBoxes(
  appId: number,
  digest: Uint8Array,
  srcAppId: bigint,
  nonce: bigint,
  recipient?: string,
) {
  return claimBoxRefs(vaultSpec, appId, digest, srcAppId, nonce, recipient)
}

export function voiClaimBoxes(
  appId: number,
  digest: Uint8Array,
  srcAppId: bigint,
  nonce: bigint,
  recipient?: string,
) {
  return claimBoxRefs(voiSpec, appId, digest, srcAppId, nonce, recipient)
}
