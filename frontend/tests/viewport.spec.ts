import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

function collectSourceFiles(dir: string): string[] {
  const results: string[] = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      results.push(...collectSourceFiles(full))
    } else if (/\.(vue|css|ts)$/.test(entry.name)) {
      results.push(full)
    }
  }
  return results
}

describe('mobile viewport & safe-area invariants', () => {
  it('every 100vh declaration in frontend/src is paired with 100dvh and safe-area-inset is configured', () => {
    const srcDir = path.resolve(process.cwd(), 'src')
    const files = collectSourceFiles(srcDir)
    let dvhCount = 0
    let safeAreaCount = 0

    for (const file of files) {
      const content = fs.readFileSync(file, 'utf-8')
      const lines = content.split(/\r?\n/)
      lines.forEach((line, idx) => {
        if (line.includes('100vh')) {
          const nearby = lines.slice(Math.max(0, idx - 1), idx + 3).join('\n')
          expect(nearby, `${path.relative(srcDir, file)}:${idx + 1} has bare 100vh without 100dvh`).toContain('100dvh')
        }
        if (line.includes('100dvh')) dvhCount += 1
        if (line.includes('env(safe-area-inset-')) safeAreaCount += 1
      })
    }

    expect(dvhCount).toBeGreaterThanOrEqual(4)
    expect(safeAreaCount).toBeGreaterThanOrEqual(3)
  })
})
