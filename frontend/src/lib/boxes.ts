import type algosdk from 'algosdk'
import { concatBytes, u64be } from './bytes'
import { namedBoxKey, vaultSpec, voiSpec, type Arc56Spec } from './arc56'
import { NONCE_PREFIX, NULLIFIER_PREFIX, TRANSFER_PREFIX } from './protocol'

export function guardianBoxRef(spec: Arc56Spec, appId: number): algosdk.BoxReference {
  return { appIndex: appId, name: namedBoxKey(spec, 'guardians') }
}

export function transferBoxKey(nonce: bigint): Uint8Array {
  return concatBytes(TRANSFER_PREFIX, u64be(nonce))
}

export function transferBoxRef(appId: number, nonce: bigint): algosdk.BoxReference {
  return { appIndex: appId, name: transferBoxKey(nonce) }
}

export function claimBoxRefs(
  spec: Arc56Spec,
  appId: number,
  digest: Uint8Array,
  srcAppId: bigint,
  nonce: bigint,
): algosdk.BoxReference[] {
  if (digest.length !== 32) {
    throw new Error('claim digest must be 32 bytes')
  }
  return [
    guardianBoxRef(spec, appId),
    { appIndex: appId, name: concatBytes(NULLIFIER_PREFIX, digest) },
    { appIndex: appId, name: concatBytes(NONCE_PREFIX, u64be(srcAppId), u64be(nonce)) },
  ]
}

export function vaultClaimBoxes(appId: number, digest: Uint8Array, srcAppId: bigint, nonce: bigint) {
  return claimBoxRefs(vaultSpec, appId, digest, srcAppId, nonce)
}

export function voiClaimBoxes(appId: number, digest: Uint8Array, srcAppId: bigint, nonce: bigint) {
  return claimBoxRefs(voiSpec, appId, digest, srcAppId, nonce)
}
