import type { Catalog } from "@/lib/api"

/** Research 页各标签页共享的调用上下文：统一错误处理与破坏性操作二次确认。 */
export type RunFn = (fn: () => Promise<void>, successMsg?: string) => Promise<void>

export type ConfirmRequest = {
  title: string
  description: string
  confirmLabel: string
  onConfirm: () => Promise<void>
}

export type AskConfirm = (req: ConfirmRequest) => void

export type TabBaseProps = {
  catalog: Catalog | null
  run: RunFn
  askConfirm: AskConfirm
}
