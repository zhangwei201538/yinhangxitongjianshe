import { describe, expect, it } from 'vitest'
import {
  isValidEmail,
  isValidHostname,
  isValidHttpUrl,
  isValidIpOrHostname,
  isValidIpv4,
  isValidIpv6,
  isValidPort,
  isValidUsername,
  validatePassword,
} from '@/utils/validation'

describe('network field validation', () => {
  it('validates IPv4 and IPv6 literals', () => {
    expect(isValidIpv4('10.0.1.10')).toBe(true)
    expect(isValidIpv4('256.0.0.1')).toBe(false)
    expect(isValidIpv4('10.0.1')).toBe(false)
    expect(isValidIpv6('2001:db8::1')).toBe(true)
    expect(isValidIpv6('fe80::1')).toBe(true)
    expect(isValidIpv6('not-an-ip')).toBe(false)
  })

  it('validates hostnames and the combined IP/domain field', () => {
    expect(isValidHostname('web-node-01')).toBe(true)
    expect(isValidHostname('db.example.internal')).toBe(true)
    expect(isValidHostname('-bad.example')).toBe(false)
    expect(isValidHostname('bad host name')).toBe(false)
    expect(isValidIpOrHostname('10.20.1.11')).toBe(true)
    expect(isValidIpOrHostname('node-01.example.internal')).toBe(true)
    expect(isValidIpOrHostname('<script>')).toBe(false)
  })

  it('enforces the 1-65535 port range', () => {
    expect(isValidPort(22)).toBe(true)
    expect(isValidPort('443')).toBe(true)
    expect(isValidPort(0)).toBe(false)
    expect(isValidPort(65536)).toBe(false)
    expect(isValidPort(22.5)).toBe(false)
  })
})

describe('identity field validation', () => {
  it('validates usernames', () => {
    expect(isValidUsername('ops_zhang')).toBe(true)
    expect(isValidUsername('ab')).toBe(false)
    expect(isValidUsername('bad name')).toBe(false)
  })

  it('validates emails and webhook URLs', () => {
    expect(isValidEmail('ops@example.internal')).toBe(true)
    expect(isValidEmail('not-an-email')).toBe(false)
    expect(isValidHttpUrl('https://hooks.example/hook')).toBe(true)
    expect(isValidHttpUrl('http://hooks.example/hook')).toBe(true)
    expect(isValidHttpUrl('ftp://hooks.example/hook')).toBe(false)
    expect(isValidHttpUrl('javascript:alert(1)')).toBe(false)
  })
})

describe('password policy mirrors the backend', () => {
  it('rejects short, single-class and username-containing passwords', () => {
    expect(validatePassword('short')).toBe('密码长度至少 8 位')
    expect(validatePassword('12345678')).toBe('密码需同时包含字母与数字/符号')
    expect(validatePassword('abcdefgh')).toBe('密码需同时包含字母与数字/符号')
    expect(validatePassword('ops_zhang1', 'ops_zhang')).toBe('密码不能包含用户名')
  })

  it('accepts a letters + digit/symbol password', () => {
    expect(validatePassword('Str0ng-pass1')).toBeNull()
    expect(validatePassword('An0ther-p2ss')).toBeNull()
  })
})
