import { spawnSync } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const rootDir = resolve(fileURLToPath(new URL('..', import.meta.url)))
const APPS = ['aam', 'dev-release', 'release-audit', 'infra', 'obs', 'itsm']

const requested = process.argv.slice(2).filter(Boolean)
const targets = requested.length > 0 ? requested : APPS

for (const appName of targets) {
  if (!APPS.includes(appName)) {
    console.error(`Unknown app "${appName}". Expected one of: ${APPS.join(', ')}`)
    process.exit(1)
  }
  console.log(`\n=== Building standalone app: ${appName} ===`)
  const res = spawnSync(
    process.execPath,
    [resolve(rootDir, 'node_modules/vite/bin/vite.js'), 'build'],
    {
      cwd: rootDir,
      env: { ...process.env, APP: appName },
      stdio: 'inherit',
    },
  )
  if (res.status !== 0) {
    process.exit(res.status ?? 1)
  }
  const indexHtml = resolve(rootDir, 'dist', appName, 'index.html')
  if (!existsSync(indexHtml)) {
    console.error(`Missing build output: ${indexHtml}`)
    process.exit(1)
  }
  const html = readFileSync(indexHtml, 'utf8')
  if (/https?:\/\//i.test(html)) {
    console.error(`External URL found in ${indexHtml}`)
    process.exit(1)
  }
}
