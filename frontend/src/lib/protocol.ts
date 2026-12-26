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

/** Production caps: $10.00 USDC at 6 decimals, refilled over one hour. */
export const HOURLY_CAP = 10_000_000n
export const HOUR_SECONDS = 3_600n

export const DEFAULT_FEE_BPS = 25n
export const DEFAULT_MIN_FEE = 100_000n
export const MAX_FEE_BPS = 100n
export const MAX_MIN_FEE = 1_000_000n
export const FEE_DENOMINATOR = 10_000n

export const NULLIFIER_PREFIX = new Uint8Array([0x43]) // "C"
export const NONCE_PREFIX = new Uint8Array([0x4e]) // "N"
export const TRANSFER_PREFIX = new Uint8Array([0x54]) // "T"
export const WALLET_BUCKET_PREFIX = new Uint8Array([0x57]) // "W"
export const FLAG_PREFIX = new Uint8Array([0x46]) // "F"

export const NULLIFIER_BOX_MBR = 2_500 + 400 * (1 + 32 + 1)
export const NONCE_BOX_MBR = 2_500 + 400 * (1 + 8 + 8 + 1)
export const CLAIM_BOX_MBR = NULLIFIER_BOX_MBR + NONCE_BOX_MBR
/** Outbound transfer record: sender(32) || recipient(32) || amount(8) || deadline(8) */
export const TRANSFER_RECORD_LENGTH = 80
export const TRANSFER_BOX_MBR = 2_500 + 400 * (1 + 8 + TRANSFER_RECORD_LENGTH)
/** Per-wallet leaky bucket: last_ts(8) || used(8) */
export const WALLET_BUCKET_VALUE_LEN = 16
export const WALLET_BUCKET_BOX_MBR = 2_500 + 400 * (1 + 32 + WALLET_BUCKET_VALUE_LEN)
export const LOCK_BOX_MBR = TRANSFER_BOX_MBR + WALLET_BUCKET_BOX_MBR
export const CLAIM_WITH_WALLET_MBR = CLAIM_BOX_MBR + WALLET_BUCKET_BOX_MBR

/** Matches tests/support.py: covers inner asset transfer + 20k opcode budget. */
export const CLAIM_APP_FEE = 200_000
export const DEFAULT_APP_FEE = 2_000

export const ALGORAND_MAINNET_USDC = 31566704n
export const ALGORAND_TESTNET_USDC = 10458941n

/** Live Algorand Mainnet <-> Voi Mainnet deployment. Env vars can override these. */
export const MAINNET_VAULT_APP_ID = 3824356928n
export const MAINNET_VOI_APP_ID = 51453010n
export const MAINNET_BUSDC_ASSET_ID = 51453042n
/**
 * Non-zero funded account used only as the sender of unsigned readonly simulate calls.
 * The zero address is omitted from encoded transactions, and unfunded senders fail fee checks.
 */
export const READONLY_SIMULATE_SENDER = 'CKGCOSFYFMP7SBTKDAOPDUKVNOSC34WI5A5U5ADCTFDKSFLDYZTE2TTYHY'

export const ZERO_ADDRESS = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAY5HFKQ'
