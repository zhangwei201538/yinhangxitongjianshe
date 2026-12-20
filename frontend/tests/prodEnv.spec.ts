import { describe, expect, it } from 'vitest'
import { containsProdEnv, isProdAsset } from '@/utils/prodEnv'

describe('prodEnv (C1 shared contract)', () => {
  it.each([
    ['prod', true],
    ['prod-db-01', true],
    ['PRODUCTION', true],
    ['prd-core', true],
    ['k8s.prod', true],
    ['product-api', false],
    ['reproduce', false],
    ['非生产环境', false],
    ['未生产', false],
    ['准生产', false],
    ['预生产', false],
    ['不生产', false],
    ['生产环境', true],
    ['核心生产集群', true],
    ['demo-workload', false],
    ['', false],
    [null, false],
    [undefined, false],
  ])('containsProdEnv(%j) === %s', (input, expected) => {
    expect(containsProdEnv(input)).toBe(expected)
  })

  it('checks group_name, region, hostname, and tags (array and object values)', () => {
    expect(isProdAsset({ group_name: '核心生产集群', region: '', hostname: 'app-1', tags: [] })).toBe(true)
    expect(isProdAsset({ group_name: 'default', region: 'cn-east-prod', hostname: 'app-1', tags: [] })).toBe(true)
    expect(isProdAsset({ group_name: 'default', region: '', hostname: 'prd-core-01', tags: [] })).toBe(true)
    expect(isProdAsset({ group_name: 'default', region: '', hostname: 'app-1', tags: ['tier:prod'] })).toBe(true)
    expect(isProdAsset({ group_name: 'default', region: '', hostname: 'app-1', tags: { env: 'production' } })).toBe(
      true,
    )
    expect(
      isProdAsset({
        group_name: '非生产环境',
        region: '准生产区',
        hostname: 'product-api-01',
        tags: ['reproduce', 'staging'],
      }),
    ).toBe(false)
  })
})
