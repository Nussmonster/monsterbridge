/**
 * Protocol constants mirrored from smart_contracts/common.py.
 * ABI selectors, getters, and named boxes come from the committed ARC-56 specs.
 * Dynamic claim-box prefixes are protocol-level and are not named ARC-56 maps.
 */
export const PROTOCOL_TAG = 'VOIUSDCBR1'
export const PROTOCOL_VERSION = 1
export const MSG_TRANSFER = 1n
export const MSG_REFUND = 7n
export const USDC_DECIMALS = 6
export const USDC_SCALE = 1_000_000n
export const UINT64_MAX = 0xffffffffffffffffn

export const NULLIFIER_PREFIX = new Uint8Array([0x43]) // "C"
export const NONCE_PREFIX = new Uint8Array([0x4e]) // "N"
export const TRANSFER_PREFIX = new Uint8Array([0x54]) // "T"

export const NULLIFIER_BOX_MBR = 2_500 + 400 * (1 + 32 + 1)
export const NONCE_BOX_MBR = 2_500 + 400 * (1 + 8 + 8 + 1)
export const CLAIM_BOX_MBR = NULLIFIER_BOX_MBR + NONCE_BOX_MBR
/** Outbound transfer record: sender(32) || recipient(32) || amount(8) || deadline(8) */
export const TRANSFER_RECORD_LENGTH = 80
export const TRANSFER_BOX_MBR = 2_500 + 400 * (1 + 8 + TRANSFER_RECORD_LENGTH)

/** Matches tests/support.py: covers inner asset transfer + 20k opcode budget. */
export const CLAIM_APP_FEE = 200_000
export const DEFAULT_APP_FEE = 2_000

export const ALGORAND_MAINNET_USDC = 31566704n
export const ALGORAND_TESTNET_USDC = 10458941n

export const ZERO_ADDRESS = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAY5HFKQ'
