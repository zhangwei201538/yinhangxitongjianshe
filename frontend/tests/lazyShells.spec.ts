import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'

const SHELL_FILES = [
  'src/views/subsystems/AamPortalView.vue',
  'src/views/subsystems/DevReleaseHubSubsystemView.vue',
  'src/views/subsystems/ReleaseAuditSubsystemView.vue',
  'src/views/InfraOpsView.vue',
  'src/views/ObservabilityCollabView.vue',
]

describe('subsystem shells lazy-load tab views', () => {
  it.each(SHELL_FILES)('%s has no static @/views imports and uses defineAsyncComponent', (relPath) => {
    const absPath = path.resolve(process.cwd(), relPath)
    const source = fs.readFileSync(absPath, 'utf-8')
    const staticViewImports = source.match(/^\s*import\s+[^;]+\s+from\s+['"]@\/views\//gm) ?? []
    expect(staticViewImports).toEqual([])
    expect(source).toContain('defineAsyncComponent')
  })
})
