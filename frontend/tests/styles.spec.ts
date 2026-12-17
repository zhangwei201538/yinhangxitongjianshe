// @vitest-environment node
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const STYLES = readFileSync(fileURLToPath(new URL('../src/styles/main.css', import.meta.url)), 'utf8')

function blockBody(selector: string): string | null {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const match = new RegExp(`${escaped}\\s*\\{([^}]*)\\}`).exec(STYLES)
  return match ? match[1] : null
}

describe('styles: no idle infinite animations', () => {
  it('never declares an infinite animation', () => {
    const infinite = [...STYLES.matchAll(/animation\s*:[^;{}]*/g)]
      .map((match) => match[0].trim())
      .filter((declaration) => declaration.includes('infinite'))
    expect(infinite).toEqual([])
  })

  it('keeps the cyber grid static (no animation, no will-change)', () => {
    const grid = blockBody('.cyber-grid')
    expect(grid, '.cyber-grid rule must exist').not.toBeNull()
    expect(grid ?? '').not.toMatch(/will-change/)
    expect(grid ?? '').not.toMatch(/animation/)
    expect(grid ?? '').toMatch(/background-image/)
    expect(grid ?? '').toMatch(/background-size/)
  })

  it('removes the looping keyframes', () => {
    for (const name of ['gridDrift', 'alertGlow', 'pulseRing']) {
      expect(STYLES).not.toMatch(new RegExp(`@keyframes\\s+${name}\\b`))
    }
  })

  it('keeps static glow and ring styling', () => {
    const glow = blockBody('.alert-critical-glow') ?? ''
    expect(glow).toMatch(/border-color/)
    expect(glow).toMatch(/box-shadow\s*:/)

    const dot = blockBody('.pulse-dot::after') ?? ''
    expect(dot).toMatch(/border\s*:\s*1\.5px solid currentColor/)
    expect(dot).toMatch(/opacity\s*:\s*0?\.45/)
    expect(dot).not.toMatch(/animation/)

    // Hover glow is opt-in only; static cards must not have a plain hover rule.
    expect(blockBody('.glass-card:hover')).toBeNull()
    const interactiveHover = blockBody('.glass-card-interactive:hover')
    expect(interactiveHover).not.toBeNull()
    expect(interactiveHover ?? '').toMatch(/box-shadow\s*:/)

    // The interactive rule (same specificity) must not hide the alert glow on hover.
    const glowHover = blockBody('.alert-critical-glow:hover')
    expect(glowHover).not.toBeNull()
    expect(glowHover ?? '').toMatch(/box-shadow\s*:/)
    expect(STYLES.indexOf('.alert-critical-glow:hover')).toBeGreaterThan(
      STYLES.indexOf('.glass-card-interactive:hover'),
    )
  })

  it('drops the now-animationless selectors from the reduced-motion block', () => {
    const reducedMotion = STYLES.slice(STYLES.indexOf('@media (prefers-reduced-motion: reduce)'))
    expect(reducedMotion).not.toMatch(/\.cyber-grid/)
    expect(reducedMotion).not.toMatch(/\.pulse-dot/)
    expect(reducedMotion).not.toMatch(/\.alert-critical-glow/)
    expect(reducedMotion).toMatch(/\.glass-card/)
  })
})
