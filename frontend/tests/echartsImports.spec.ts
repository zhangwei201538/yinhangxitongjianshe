// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const SRC_DIR = fileURLToPath(new URL('../src', import.meta.url))

const REQUIRED_REGISTRATIONS: Array<[module: string, names: string[]]> = [
  ['echarts/charts', ['LineChart', 'BarChart', 'HeatmapChart', 'GraphChart']],
  [
    'echarts/components',
    ['GridComponent', 'TooltipComponent', 'LegendComponent', 'VisualMapContinuousComponent'],
  ],
  ['echarts/renderers', ['CanvasRenderer']],
]

function sourceFiles(dir: string = SRC_DIR, collected: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) sourceFiles(path, collected)
    else if (entry.name.endsWith('.ts') || entry.name.endsWith('.vue')) collected.push(path)
  }
  return collected
}

function isTypeOnlyClause(clause: string): boolean {
  const trimmed = clause.trim()
  if (/^type\s/.test(trimmed)) return true
  if (!trimmed.startsWith('{')) return false
  const specifiers = trimmed
    .replace(/[{}]/g, '')
    .split(',')
    .map((specifier) => specifier.trim())
    .filter(Boolean)
  return specifiers.length > 0 && specifiers.every((specifier) => /^type\s/.test(specifier))
}

function runtimeFullEntryImports(): string[] {
  const offenders: string[] = []
  const namedImport = /import\s+([^'"]+?)\s+from\s+['"]echarts['"]/g
  const sideEffectImport = /import\s+['"]echarts['"]/
  const dynamicImport = /import\s*\(\s*['"]echarts['"]\s*\)/

  for (const file of sourceFiles()) {
    const source = readFileSync(file, 'utf8')
    const relativePath = relative(SRC_DIR, file)
    for (const match of source.matchAll(namedImport)) {
      const clause = match[1] ?? ''
      if (!isTypeOnlyClause(clause)) {
        offenders.push(`${relativePath}: import ${clause.trim()} from 'echarts'`)
      }
    }
    if (sideEffectImport.test(source)) offenders.push(`${relativePath}: side-effect import 'echarts'`)
    if (dynamicImport.test(source)) offenders.push(`${relativePath}: dynamic import('echarts')`)
  }
  return offenders
}

function importedNames(source: string, moduleName: string): string[] {
  const pattern = new RegExp(`import\\s+(?:type\\s+)?\\{([^}]+)\\}\\s*from\\s*["']${moduleName}["']`, 'g')
  return [...source.matchAll(pattern)]
    .flatMap((match) => (match[1] ?? '').split(','))
    .map((specifier) => specifier.trim().split(/\s+as\s+/)[0]!.trim())
    .filter(Boolean)
}

describe('echarts bundling', () => {
  it('never imports the full echarts entry at runtime (type-only imports are fine)', () => {
    expect(runtimeFullEntryImports()).toEqual([])
  })

  it('registers every capability the option builders rely on', () => {
    const registration = readFileSync(join(SRC_DIR, 'charts', 'echarts.ts'), 'utf8')

    expect(importedNames(registration, 'echarts/core')).toEqual(expect.arrayContaining(['use']))
    for (const [moduleName, names] of REQUIRED_REGISTRATIONS) {
      expect(importedNames(registration, moduleName), `${moduleName} imports`).toEqual(
        expect.arrayContaining(names),
      )
    }

    const useCall = /use\(\s*\[([\s\S]*?)\]\s*\)/.exec(registration)
    expect(useCall, 'registration module must call use([...])').not.toBeNull()
    for (const [, names] of REQUIRED_REGISTRATIONS) {
      for (const name of names) {
        expect(useCall?.[1] ?? '', `use([...]) must include ${name}`).toMatch(
          new RegExp(`\\b${name}\\b`),
        )
      }
    }

    const exported = [...registration.matchAll(/export\s*\{([^}]+)\}/g)]
      .flatMap((match) => (match[1] ?? '').split(','))
      .map((specifier) => specifier.trim())
    expect(exported).toEqual(expect.arrayContaining(['graphic', 'init']))
  })

  it('routes runtime chart imports through the registration module', () => {
    const options = readFileSync(join(SRC_DIR, 'charts', 'options.ts'), 'utf8')
    const panel = readFileSync(join(SRC_DIR, 'components', 'ChartPanel.vue'), 'utf8')

    expect(options).toMatch(
      /import\s*\{[^}]*\bgraphic\b[^}]*\}\s*from\s*['"]@\/charts\/echarts['"]/,
    )
    expect(panel).toMatch(/import\s*\{[^}]*\binit\b[^}]*\}\s*from\s*['"]@\/charts\/echarts['"]/)
  })
})
