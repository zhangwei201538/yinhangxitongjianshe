<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { isTopModal, modalStackSize, popModal, pushModal } from '@/composables/modalStack'

const props = withDefaults(
  defineProps<{
    title: string
    widthClass?: string
    danger?: boolean
    closeOnOverlay?: boolean
    closable?: boolean
    focusSelector?: string
  }>(),
  {
    widthClass: 'max-w-md',
    danger: false,
    closeOnOverlay: true,
    closable: true,
    focusSelector: '',
  },
)

const emit = defineEmits<{ (event: 'close'): void }>()

const dialog = ref<HTMLElement | null>(null)
const titleId = `modal-title-${Math.random().toString(36).slice(2, 9)}`
let modalId = 0
let previouslyFocused: Element | null = null
let keydownHandler: ((event: KeyboardEvent) => void) | null = null

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

function focusables(): HTMLElement[] {
  if (!dialog.value) return []
  return Array.from(dialog.value.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (element) => element.offsetParent !== null,
  )
}

function handleKeydown(event: KeyboardEvent): void {
  if (!isTopModal(modalId)) return
  if (event.key === 'Escape') {
    event.preventDefault()
    // Do not let Escape also close the alert drawer / sidebar behind the modal.
    event.stopPropagation()
    if (props.closable) emit('close')
    return
  }
  if (event.key !== 'Tab') return
  const nodes = focusables()
  const active = document.activeElement
  // Focus escaped the dialog (e.g. browser chrome or a teleport overlay): pull it back.
  if (!active || !dialog.value?.contains(active)) {
    event.preventDefault()
    ;(nodes[0] ?? dialog.value)?.focus()
    return
  }
  if (nodes.length === 0) {
    event.preventDefault()
    dialog.value?.focus()
    return
  }
  const first = nodes[0]
  const last = nodes[nodes.length - 1]
  if (event.shiftKey && (active === first || active === dialog.value)) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && active === last) {
    event.preventDefault()
    first.focus()
  }
}

function onOverlayClick(): void {
  if (props.closable && props.closeOnOverlay) emit('close')
}

/* Body scroll lock shared through the modal stack so nested modals never
   restore `overflow` while another modal is still open. */
function lockBodyScroll(): void {
  document.body.style.overflow = 'hidden'
}

function unlockBodyScroll(): void {
  document.body.style.overflow = ''
}

onMounted(async () => {
  previouslyFocused = document.activeElement
  modalId = pushModal()
  lockBodyScroll()
  keydownHandler = handleKeydown
  document.addEventListener('keydown', keydownHandler, true)
  await nextTick()
  const preferred = props.focusSelector ? dialog.value?.querySelector<HTMLElement>(props.focusSelector) : null
  const target = preferred ?? focusables()[0] ?? dialog.value
  target?.focus()
})

onBeforeUnmount(() => {
  if (keydownHandler) document.removeEventListener('keydown', keydownHandler, true)
  popModal(modalId)
  // Only the last remaining modal owns the scroll lock; nested modals must not
  // restore body scrolling while an outer modal is still open.
  if (modalStackSize() === 0) unlockBodyScroll()
  if (previouslyFocused instanceof HTMLElement && document.contains(previouslyFocused)) {
    previouslyFocused.focus()
  }
})
</script>

<template>
  <Teleport to="body">
    <!-- items-start + my-auto keeps tall dialogs scrollable on short viewports:
         the container scrolls from the top instead of clipping the header. -->
    <div
      class="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/55 p-4 sm:p-6"
      @mousedown.self="onOverlayClick"
    >
      <div
        ref="dialog"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="titleId"
        tabindex="-1"
        class="surface-card my-auto w-full rounded-overlay p-6 shadow-overlay outline-none"
        :class="[widthClass, danger ? 'border-status-danger/60' : 'border-line-strong']"
      >
        <div class="mb-3 flex items-start justify-between gap-3 border-b border-line pb-2.5">
          <h3 :id="titleId" class="text-base font-semibold" :class="danger ? 'text-status-danger' : 'text-ink-strong'">
            {{ title }}
          </h3>
          <button
            v-if="closable"
            type="button"
            class="rounded-control px-1.5 py-0.5 text-ink-subtle hover:bg-surface-hover hover:text-ink-strong"
            aria-label="关闭对话框"
            @click="emit('close')"
          >
            ✕
          </button>
        </div>
        <div class="space-y-3 text-xs">
          <slot />
        </div>
        <div class="flex justify-end gap-2 pt-3">
          <slot name="footer" />
        </div>
      </div>
    </div>
  </Teleport>
</template>
