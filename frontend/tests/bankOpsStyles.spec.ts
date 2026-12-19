import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const css = readFileSync(resolve(__dirname, '../src/styles/bank-ops.css'), 'utf8')
const shell = readFileSync(resolve(__dirname, '../src/components/BankOpsShell.vue'), 'utf8')
const infraRouter = readFileSync(resolve(__dirname, '../apps/infra/router.ts'), 'utf8')
const obsRouter = readFileSync(resolve(__dirname, '../apps/obs/router.ts'), 'utf8')

describe('银行子系统离线视觉规范', () => {
  it('使用银行红 #DC4446 顶栏/侧栏与纯白 #FFFFFF 工作区', () => {
    expect(css).toMatch(/--b-red:\s*#dc4446/i)
    expect(css).toMatch(/--b-white:\s*#ffffff/i)
    expect(css).toMatch(/\.bank-top\s*\{[^}]*background:\s*var\(--b-red\)/)
    expect(css).toMatch(/\.bank-side\s*\{[^}]*background:\s*var\(--b-red\)/)
    expect(css).toMatch(/\.bank-work\s*\{[^}]*background:\s*var\(--b-white\)/)
    expect(css).toMatch(/\.bank-tab\s*\{[^}]*font-weight:\s*700/)
    expect(css).toMatch(/\.bank-side-name\s*\{[^}]*font-weight:\s*500/)
  })

  it('不含外部 CDN / 字体 / 远程图片依赖', () => {
    expect(css).not.toMatch(/https?:\/\//i)
    expect(css).not.toMatch(/@import\s+(url\()?['"]?https?:/i)
    expect(css).not.toMatch(/url\(\s*['"]?\/\//i)
    expect(shell).not.toMatch(/https?:\/\//i)
  })

  it('顶栏主功能页签在中等宽度换行到独立行，且溢出时不会被居中裁切', () => {
    expect(css).toMatch(/\.bank-tabs\s*\{[^}]*justify-content:\s*flex-start;[^}]*justify-content:\s*safe center;/)
    expect(css).toMatch(/@media\s*\(max-width:\s*1660px\)\s*\{[\s\S]*?\.bank-tabs\s*\{[^}]*grid-column:\s*1 \/ -1/)
    expect(css).toMatch(
      /@media\s*\(max-width:\s*1660px\)\s*\{[\s\S]*?\.bank-tabs\s*\{[^}]*justify-content:\s*flex-start;/,
    )
  })

  it('独立子系统路由注册 infra / obs 页面', () => {
    expect(infraRouter).toContain("path: '/'")
    expect(infraRouter).toContain("import('@/views/InfraOpsView.vue')")
    expect(obsRouter).toContain("path: '/'")
    expect(obsRouter).toContain("import('@/views/ObservabilityCollabView.vue')")
  })
})
