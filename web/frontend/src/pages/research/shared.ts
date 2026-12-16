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

/** 确定性示例收益矩阵，用于一键体验稳健性检验与队列任务。 */
export function sampleReturns(): number[][] {
  const out: number[][] = []
  for (let t = 0; t < 160; t++) {
    const row: number[] = []
    for (let s = 0; s < 4; s++) {
      const drift = 0.0002 + 0.0001 * s
      const noise = Math.sin(t * 0.13 + s * 1.7) * 0.006 + Math.cos(t * 0.37 + s) * 0.004
      row.push(Number((drift + noise).toFixed(6)))
    }
    out.push(row)
  }
  return out
}
