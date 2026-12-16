import * as React from "react"
import { CheckCircle2, AlertCircle, Info, X } from "lucide-react"
import { cn } from "@/lib/utils"

type ToastKind = "success" | "error" | "info"

export type ToastItem = {
  id: number
  kind: ToastKind
  title: string
  description?: string
}

type Listener = (items: ToastItem[]) => void

let items: ToastItem[] = []
let seq = 0
const listeners = new Set<Listener>()

function emit() {
  const snapshot = items
  listeners.forEach((fn) => fn(snapshot))
}

export function dismissToast(id: number) {
  items = items.filter((t) => t.id !== id)
  emit()
}

function pushToast(kind: ToastKind, title: string, description?: string) {
  const id = ++seq
  items = [...items.slice(-3), { id, kind, title, description }]
  emit()
  if (typeof window !== "undefined") {
    window.setTimeout(() => dismissToast(id), kind === "error" ? 6000 : 3800)
  }
  return id
}

/**
 * 轻量全局提示：页面任意位置可调用 toast.success/error/info，
 * 由 AppShell 中的 <ToastViewport /> 统一渲染（含无障碍 live region）。
 */
export const toast = {
  success: (title: string, description?: string) => pushToast("success", title, description),
  error: (title: string, description?: string) => pushToast("error", title, description),
  info: (title: string, description?: string) => pushToast("info", title, description),
}

const KIND_STYLE: Record<ToastKind, { icon: React.ElementType; className: string; iconClass: string }> = {
  success: { icon: CheckCircle2, className: "border-emerald-200 bg-emerald-50/95", iconClass: "text-emerald-600" },
  error: { icon: AlertCircle, className: "border-red-200 bg-red-50/95", iconClass: "text-red-600" },
  info: { icon: Info, className: "border-sky-200 bg-sky-50/95", iconClass: "text-sky-600" },
}

export function ToastViewport() {
  const [list, setList] = React.useState<ToastItem[]>(items)

  React.useEffect(() => {
    const listener: Listener = (next) => setList(next)
    listeners.add(listener)
    setList(items)
    return () => { listeners.delete(listener) }
  }, [])

  if (list.length === 0) return null
  return (
    <div
      className="pointer-events-none fixed bottom-4 right-4 z-[100] flex w-[min(360px,calc(100vw-2rem))] flex-col gap-2"
      aria-live="polite"
      aria-atomic="false"
    >
      {list.map((t) => {
        const style = KIND_STYLE[t.kind]
        const Icon = style.icon
        return (
          <div
            key={t.id}
            role={t.kind === "error" ? "alert" : "status"}
            className={cn(
              "pointer-events-auto flex items-start gap-2.5 rounded-lg border p-3 shadow-lg backdrop-blur",
              style.className
            )}
          >
            <Icon className={cn("mt-0.5 h-4 w-4 shrink-0", style.iconClass)} />
            <div className="min-w-0 flex-1">
              <p className="text-xs font-semibold text-foreground">{t.title}</p>
              {t.description && (
                <p className="mt-0.5 break-words text-[11px] leading-relaxed text-muted-foreground">{t.description}</p>
              )}
            </div>
            <button
              type="button"
              aria-label="关闭提示"
              onClick={() => dismissToast(t.id)}
              className="rounded p-0.5 text-muted-foreground transition-colors hover:bg-black/5 hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )
      })}
    </div>
  )
}
