import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

/**
 * Frontend API Contract Manifest (aligned with docs/handoff/api-contract.md).
 * Every exported function in src/api/bankPlatform.ts must map to an approved method + path pair.
 */
const BANK_PLATFORM_API_CONTRACT: Record<string, { method: string; pathPattern: RegExp }> = {
  getCapabilities: { method: 'GET', pathPattern: /^\/system\/capabilities$/ },

  listAllApps: { method: 'GET', pathPattern: /^\/apps\$\{toQueryString\(\{ scope: 'all'/ },
  listMyApps: { method: 'GET', pathPattern: /^\/apps\/my$/ },
  listApps: { method: 'GET', pathPattern: /^\/apps\$\{toQueryString\(/ },
  createApp: { method: 'POST', pathPattern: /^\/apps$/ },
  getAppDetail: { method: 'GET', pathPattern: /^\/apps\/\$\{appId\}$/ },
  updateApp: { method: 'PUT', pathPattern: /^\/apps\/\$\{appId\}$/ },
  listAppServers: { method: 'GET', pathPattern: /^\/apps\/\$\{appId\}\/servers$/ },
  bindAppServers: { method: 'POST', pathPattern: /^\/apps\/\$\{appId\}\/servers$/ },
  updateAppArchitecture: { method: 'PUT', pathPattern: /^\/apps\/\$\{appId\}\/architecture$/ },
  uploadAppArchitecture: { method: 'POSTFORMDATA', pathPattern: /^\/apps\/\$\{appId\}\/architecture\/upload$/ },
  listAppMembers: { method: 'GET', pathPattern: /^\/apps\/\$\{appId\}\/members$/ },
  listAppAnnouncements: { method: 'GET', pathPattern: /^\/apps\/\$\{appId\}\/announcements$/ },
  createAppAnnouncement: { method: 'POST', pathPattern: /^\/apps\/\$\{appId\}\/announcements$/ },
  updateAppAnnouncement: { method: 'PUT', pathPattern: /^\/apps\/\$\{appId\}\/announcements\/\$\{annId\}$/ },
  deleteAppAnnouncement: { method: 'DEL', pathPattern: /^\/apps\/\$\{appId\}\/announcements\/\$\{annId\}$/ },

  createPermissionRequest: { method: 'POST', pathPattern: /^\/permissions\/requests$/ },
  listMyPermissionRequests: { method: 'GET', pathPattern: /^\/permissions\/requests\/mine$/ },
  listPendingPermissionRequests: { method: 'GET', pathPattern: /^\/permissions\/requests\/pending$/ },
  reviewPermissionRequest: { method: 'POST', pathPattern: /^\/permissions\/requests\/\$\{reqId\}\/review$/ },
  listMyActivePermissions: { method: 'GET', pathPattern: /^\/permissions\/my$/ },
  listAppPermissionGrants: { method: 'GET', pathPattern: /^\/permissions\/apps\/\$\{appId\}\/grants$/ },
  revokePermissionGrant: { method: 'POST', pathPattern: /^\/permissions\/grants\/\$\{grantId\}\/revoke$/ },
  revokePermission: { method: 'DEL', pathPattern: /^\/permissions\/\$\{permId\}$/ },

  listVariables: { method: 'GET', pathPattern: /^\/variables/ },
  getEffectiveVariables: { method: 'GET', pathPattern: /^\/variables\/effective/ },
  createVariable: { method: 'POST', pathPattern: /^\/variables$/ },
  updateVariable: { method: 'PUT', pathPattern: /^\/variables\/\$\{varId\}$/ },
  deleteVariable: { method: 'DEL', pathPattern: /^\/variables\/\$\{varId\}/ },
  downloadVariableExcelTemplate: { method: 'DOWNLOAD', pathPattern: /^\/variables\/excel\/template$/ },
  exportVariablesExcel: { method: 'DOWNLOAD', pathPattern: /^\/variables\/excel\/export/ },
  previewVariablesExcelImport: { method: 'POSTFORMDATA', pathPattern: /^\/variables\/excel\/import\/preview$/ },
  commitVariablesExcelImport: { method: 'POST', pathPattern: /^\/variables\/excel\/import\/commit$/ },

  listRegistryImages: { method: 'GET', pathPattern: /^\/registries\/images/ },
  registerDevImage: { method: 'POST', pathPattern: /^\/registries\/images$/ },
  promoteRegistryImage: { method: 'POST', pathPattern: /^\/registries\/promote$/ },
  listImagePromotions: { method: 'GET', pathPattern: /^\/registries\/promotions/ },
  runQaSecondaryDiff: { method: 'POST', pathPattern: /^\/registries\/qa\/secondary-diff$/ },
  freezeReleaseBundle: { method: 'POST', pathPattern: /^\/registries\/bundles\/freeze$/ },
  listReleaseBundles: { method: 'GET', pathPattern: /^\/registries\/bundles/ },
  getReleaseBundleDetail: { method: 'GET', pathPattern: /^\/registries\/bundles\/\$\{bundleId\}$/ },
  exportReleaseBundle: { method: 'DOWNLOAD', pathPattern: /^\/registries\/bundles\/\$\{bundleId\}\/export$/ },

  getPipelineTemplates: { method: 'GET', pathPattern: /^\/pipelines\/templates$/ },
  listPipelines: { method: 'GET', pathPattern: /^\/pipelines/ },
  createPipeline: { method: 'POST', pathPattern: /^\/pipelines$/ },
  getPipeline: { method: 'GET', pathPattern: /^\/pipelines\/\$\{pipelineId\}$/ },
  updatePipeline: { method: 'PUT', pathPattern: /^\/pipelines\/\$\{pipelineId\}$/ },
  deletePipeline: { method: 'DEL', pathPattern: /^\/pipelines\/\$\{pipelineId\}$/ },
  triggerPipelineRun: { method: 'POST', pathPattern: /^\/pipelines\/\$\{pipelineId\}\/runs$/ },
  listPipelineRuns: { method: 'GET', pathPattern: /^\/pipelines\/runs/ },
  getPipelineRunDetail: { method: 'GET', pathPattern: /^\/pipelines\/runs\/\$\{runId\}$/ },
  getPipelineRunSteps: { method: 'GET', pathPattern: /^\/pipelines\/runs\/\$\{runId\}\/steps$/ },
  qaSignoffPipelineRun: { method: 'POST', pathPattern: /^\/pipelines\/runs\/\$\{runId\}\/qa-signoff$/ },
  opsApprovePipelineRun: { method: 'POST', pathPattern: /^\/pipelines\/runs\/\$\{runId\}\/ops-approve$/ },
  rollbackPipelineRun: { method: 'POST', pathPattern: /^\/pipelines\/runs\/\$\{runId\}\/rollback$/ },
  cancelPipelineRun: { method: 'POST', pathPattern: /^\/pipelines\/runs\/\$\{runId\}\/cancel$/ },

  listMentionCandidates: { method: 'GET', pathPattern: /^\/collaborations\/mention-candidates/ },
  listCollaborations: { method: 'GET', pathPattern: /^\/collaborations/ },
  createCollaboration: { method: 'POST', pathPattern: /^\/collaborations$/ },
  getCollaboration: { method: 'GET', pathPattern: /^\/collaborations\/\$\{collabId\}$/ },
  addCollaborationComment: { method: 'POST', pathPattern: /^\/collaborations\/\$\{collabId\}\/comments$/ },
  updateCollaborationStatus: { method: 'PATCH', pathPattern: /^\/collaborations\/\$\{collabId\}\/status$/ },
  promoteCollaborationToWiki: { method: 'POST', pathPattern: /^\/collaborations\/\$\{collabId\}\/promote-to-wiki$/ },

  listNotifications: { method: 'GET', pathPattern: /^\/notifications/ },
  markNotificationRead: { method: 'POST', pathPattern: /^\/notifications\/\$\{notifId\}\/read$/ },
  markAllNotificationsRead: { method: 'POST', pathPattern: /^\/notifications\/read-all$/ },

  listWikiPages: { method: 'GET', pathPattern: /^\/wiki/ },
  createWikiPage: { method: 'POST', pathPattern: /^\/wiki$/ },
  getWikiPage: { method: 'GET', pathPattern: /^\/wiki\/\$\{pageId\}$/ },
  updateWikiPage: { method: 'PUT', pathPattern: /^\/wiki\/\$\{pageId\}$/ },
  deleteWikiPage: { method: 'DEL', pathPattern: /^\/wiki\/\$\{pageId\}$/ },
  listWikiVersions: { method: 'GET', pathPattern: /^\/wiki\/\$\{pageId\}\/versions$/ },
  getWikiVersion: { method: 'GET', pathPattern: /^\/wiki\/\$\{pageId\}\/versions\/\$\{version\}$/ },
  restoreWikiVersion: { method: 'POST', pathPattern: /^\/wiki\/\$\{pageId\}\/versions\/\$\{version\}\/restore$/ },
  rollbackWikiVersion: { method: 'POST', pathPattern: /^\/wiki\/\$\{pageId\}\/rollback\/\$\{version\}$/ },
  uploadWikiPageImage: { method: 'POSTFORMDATA', pathPattern: /^\/wiki\/\$\{pageId\}\/images$/ },
  uploadWikiAttachment: { method: 'POSTFORMDATA', pathPattern: /^\/wiki\/attachments\/upload\?app_id=\$\{appId\}$/ },

  listPackages: { method: 'GET', pathPattern: /^\/packages/ },
  uploadPackage: { method: 'POSTFORMDATA', pathPattern: /^\/packages\/upload$/ },
  registerExternalPackage: { method: 'POST', pathPattern: /^\/packages\/register$/ },
  updatePackageStatus: { method: 'PATCH', pathPattern: /^\/packages\/\$\{pkgId\}\/status$/ },
  downloadUploadedPackage: { method: 'DOWNLOAD', pathPattern: /^\/packages\/\$\{pkgId\}\/download$/ },
  getExternalPackageDownload: { method: 'GET', pathPattern: /^\/packages\/\$\{pkgId\}\/download$/ },
  listPackageDownloads: { method: 'GET', pathPattern: /^\/packages\/\$\{pkgId\}\/downloads/ },
}

describe('API Layer Contract Consistency (bankPlatform.ts)', () => {
  it('ensures every exported bankPlatform function matches its documented method and endpoint path', () => {
    const barrel = readFileSync(resolve(__dirname, '../src/api/bankPlatform.ts'), 'utf8')
    const reexportRe = /^export\s+\*\s+from\s+['"]@\/api\/([^'"]+)['"]/gm
    const moduleSources: string[] = [barrel]
    let reMatch: RegExpExecArray | null
    while ((reMatch = reexportRe.exec(barrel)) !== null) {
      moduleSources.push(readFileSync(resolve(__dirname, `../src/api/${reMatch[1]}.ts`), 'utf8'))
    }
    const source = moduleSources.join('\n')
    const exportPattern = /^export\s+(?:async\s+)?function\s+([A-Za-z0-9_]+)\s*\(/gm
    const exportedNames: string[] = []
    let match: RegExpExecArray | null
    while ((match = exportPattern.exec(source)) !== null) {
      exportedNames.push(match[1])
    }

    expect(exportedNames.length).toBeGreaterThan(50)
    expect(exportedNames.sort()).toEqual(Object.keys(BANK_PLATFORM_API_CONTRACT).sort())

    for (let i = 0; i < exportedNames.length; i += 1) {
      const fnName = exportedNames[i]
      const fnHeaderRe = new RegExp(`export\\s+(?:async\\s+)?function\\s+${fnName}\\s*\\(`)
      const fnHeaderMatch = fnHeaderRe.exec(source)
      expect(fnHeaderMatch, `Cannot locate export header for ${fnName}`).not.toBeNull()
      const startIdx = fnHeaderMatch!.index
      const nextExportIdx = source.indexOf('\nexport ', startIdx + 1)
      const body = nextExportIdx === -1 ? source.slice(startIdx) : source.slice(startIdx, nextExportIdx)

      const apiCall = /api\.(get|post|put|patch|del|postFormData|download)(?:<[\s\S]*?>)?\(\s*([`'"])([\s\S]*?)\2/.exec(
        body,
      )
      expect(apiCall, `Missing api.* call in ${fnName}`).not.toBeNull()
      const method = apiCall![1].toUpperCase()
      const rawPath = apiCall![3].trim()

      const spec = BANK_PLATFORM_API_CONTRACT[fnName]
      expect(method, `Method mismatch for ${fnName}`).toBe(spec.method)
      expect(rawPath, `Path mismatch for ${fnName}`).toMatch(spec.pathPattern)
    }
  })
})
