import { reactive, ref, type Ref } from 'vue'
import { createAamClient, updateAamClient, type AamOidcClientItem } from '@/api/aamPortal'
import { useUiStore } from '@/stores/ui'

export function useAamClients(reload: () => Promise<void>) {
  const ui = useUiStore()
  const issuedSecretBanner = ref('')

  const clientForm = reactive({
    editing: false,
    client_id: '',
    client_name: '',
    app_code: '',
    redirect_uris_text: 'http://localhost:8000/api/v1/auth/aam/callback',
    scopes: 'openid profile email roles',
    require_pkce: true,
    token_ttl_minutes: 30,
    owner: '平台研发部',
  })

  function startNewClient(): void {
    clientForm.editing = false
    clientForm.client_id = ''
    clientForm.client_name = ''
    clientForm.app_code = ''
    clientForm.redirect_uris_text = 'http://localhost:8000/api/v1/auth/aam/callback'
    clientForm.scopes = 'openid profile email roles'
    clientForm.require_pkce = true
    clientForm.token_ttl_minutes = 30
    clientForm.owner = '平台研发部'
  }

  function startEditClient(c: AamOidcClientItem): void {
    clientForm.editing = true
    clientForm.client_id = c.client_id
    clientForm.client_name = c.client_name
    clientForm.app_code = c.app_code
    clientForm.redirect_uris_text = (c.redirect_uris || []).join('\n')
    clientForm.scopes = c.scopes
    clientForm.require_pkce = c.require_pkce
    clientForm.token_ttl_minutes = c.token_ttl_minutes
    clientForm.owner = c.owner
  }

  async function submitClientForm(): Promise<void> {
    const uris = clientForm.redirect_uris_text
      .split(/[\n,]/)
      .map((s) => s.trim())
      .filter(Boolean)
    try {
      if (clientForm.editing) {
        await updateAamClient(clientForm.client_id, {
          client_name: clientForm.client_name,
          app_code: clientForm.app_code,
          redirect_uris: uris,
          scopes: clientForm.scopes,
          require_pkce: clientForm.require_pkce,
          token_ttl_minutes: clientForm.token_ttl_minutes,
          owner: clientForm.owner,
        })
        ui.notify('OIDC 客户端配置已更新', 'success')
      } else {
        const created = await createAamClient({
          client_id: clientForm.client_id,
          client_name: clientForm.client_name,
          app_code: clientForm.app_code,
          redirect_uris: uris,
          scopes: clientForm.scopes,
          require_pkce: clientForm.require_pkce,
          token_ttl_minutes: clientForm.token_ttl_minutes,
          owner: clientForm.owner,
        })
        if (created.client_secret) {
          issuedSecretBanner.value = `新客户端 ${created.client_id} 密钥（仅展示一次）：${created.client_secret}`
        }
        ui.notify('OIDC 客户端注册成功', 'success')
      }
      await reload()
    } catch (err) {
      ui.notify((err as Error).message || '保存 OIDC 客户端失败', 'error')
    }
  }

  async function rotateClientSecret(clientId: string): Promise<void> {
    try {
      const updated = await updateAamClient(clientId, { rotate_secret: true })
      if (updated.client_secret) {
        issuedSecretBanner.value = `客户端 ${clientId} 新密钥（仅展示一次）：${updated.client_secret}`
      }
      ui.notify('客户端密钥已轮换', 'success')
      await reload()
    } catch (err) {
      ui.notify((err as Error).message || '密钥轮换失败', 'error')
    }
  }

  return {
    clientForm,
    issuedSecretBanner: issuedSecretBanner as Ref<string>,
    startNewClient,
    startEditClient,
    submitClientForm,
    rotateClientSecret,
  }
}
