import { describe, expect, it } from 'vitest'
import { defaultConfig, pinOfficialUsdc, sanitizeConfig } from '../lib/config'

describe('localStorage config validation and pinned USDC ids', () => {
  it('pins official USDC asset ids on testnet and mainnet', () => {
    expect(defaultConfig('testnet').usdcAssetId).toBe('10458941')
    expect(defaultConfig('mainnet').usdcAssetId).toBe('31566704')
    expect(pinOfficialUsdc({ ...defaultConfig('testnet'), usdcAssetId: '1' }).usdcAssetId).toBe('10458941')
    expect(pinOfficialUsdc({ ...defaultConfig('mainnet'), usdcAssetId: '1' }).usdcAssetId).toBe('31566704')
  })

  it('defaults to the live mainnet deployment ids without env vars', () => {
    const config = defaultConfig()
    expect(config.environment).toBe('mainnet')
    expect(config.vaultAppId).toBe('3824356928')
    expect(config.voiAppId).toBe('51453010')
    expect(config.usdcAssetId).toBe('31566704')
    expect(config.busdcAssetId).toBe('51453042')
    expect(defaultConfig('mainnet')).toMatchObject({
      vaultAppId: '3824356928',
      voiAppId: '51453010',
      usdcAssetId: '31566704',
      busdcAssetId: '51453042',
    })
  })

  it('leaves testnet and localnet app ids blank unless env vars are set', () => {
    expect(defaultConfig('testnet').vaultAppId).toBe('')
    expect(defaultConfig('testnet').voiAppId).toBe('')
    expect(defaultConfig('testnet').busdcAssetId).toBe('')
    expect(defaultConfig('localnet').vaultAppId).toBe('')
    expect(defaultConfig('localnet').voiAppId).toBe('')
  })

  it('keeps a custom USDC asset id on localnet', () => {
    const sanitized = sanitizeConfig({
      ...defaultConfig('localnet'),
      usdcAssetId: '12345',
    })
    expect(sanitized?.usdcAssetId).toBe('12345')
  })

  it('rejects malformed app ids, URLs, and types', () => {
    expect(sanitizeConfig(null)).toBeNull()
    expect(sanitizeConfig({ environment: 'bogus' })).toBeNull()
    expect(sanitizeConfig({ ...defaultConfig('testnet'), vaultAppId: 'abc' })).toBeNull()
    expect(
      sanitizeConfig({
        ...defaultConfig('localnet'),
        localAlgorand: { baseServer: 'not-a-url', port: '', token: '' },
      }),
    ).toBeNull()
    expect(
      sanitizeConfig({
        ...defaultConfig('localnet'),
        localVoi: { baseServer: 'ftp://example.com', port: '', token: '' },
      }),
    ).toBeNull()
  })

  it('falls back field defaults when optional values are omitted', () => {
    const sanitized = sanitizeConfig({ environment: 'testnet' })
    expect(sanitized?.environment).toBe('testnet')
    expect(sanitized?.usdcAssetId).toBe('10458941')
    expect(sanitized?.vaultAppId).toBe('')
  })

  it('fills live mainnet ids when a stored config omits them', () => {
    const sanitized = sanitizeConfig({ environment: 'mainnet' })
    expect(sanitized?.environment).toBe('mainnet')
    expect(sanitized?.vaultAppId).toBe('3824356928')
    expect(sanitized?.voiAppId).toBe('51453010')
    expect(sanitized?.usdcAssetId).toBe('31566704')
    expect(sanitized?.busdcAssetId).toBe('51453042')
  })
})
