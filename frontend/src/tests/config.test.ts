import { describe, expect, it } from 'vitest'
import { defaultConfig, pinOfficialUsdc, sanitizeConfig } from '../lib/config'

describe('localStorage config validation and pinned USDC ids', () => {
  it('pins official USDC asset ids on testnet and mainnet', () => {
    expect(defaultConfig('testnet').usdcAssetId).toBe('10458941')
    expect(defaultConfig('mainnet').usdcAssetId).toBe('31566704')
    expect(pinOfficialUsdc({ ...defaultConfig('testnet'), usdcAssetId: '1' }).usdcAssetId).toBe('10458941')
    expect(pinOfficialUsdc({ ...defaultConfig('mainnet'), usdcAssetId: '1' }).usdcAssetId).toBe('31566704')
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
  })
})
