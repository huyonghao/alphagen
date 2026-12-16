import * as React from "react"
import { useNavigate } from "react-router-dom"
import { Search, CornerDownLeft, FileText, Braces, ArrowRight, Layers3, Database, Settings2, FlaskConical, LineChart, GitCompareArrows, ShieldCheck, LayoutDashboard } from "lucide-react"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import { api, type Catalog } from "@/lib/api"
import { cn } from "@/lib/utils"
import { toast } from "@/components/Toast"

type Entry = {
  id: string
  group: string
  label: string
  hint?: string
  icon?: React.ElementType
  run: () => void
}

const PAGE_ICONS: Record<string, React.ElementType> = {
  "/": LayoutDashboard,
  "/data": Database,
  "/settings": Settings2,
  "/mining": FlaskConical,
  "/pool": Layers3,
  "/expression": Braces,
  "/backtest": LineChart,
  "/compare": GitCompareArrows,
  "/research": ShieldCheck,
}

const PAGES: { to: string; label: string; sub: string }[] = [
  { to: "/", label: "总览", sub: "全局状态与近期活动" },
  { to: "/data", label: "数据管理", sub: "上传 / 生成 / 预览 OHLCV" },
  { to: "/settings", label: "全局配置", sub: "算子、常数、环境与依赖" },
  { to: "/mining", label: "因子挖掘", sub: "选择算法并启动训练" },
  { to: "/pool", label: "因子池", sub: "查看因子、权重与 IC" },
  { to: "/expression", label: "表达式实验室", sub: "编写 / 校验 / 实时评估" },
  { to: "/backtest", label: "策略回测", sub: "用因子运行回测" },
  { to: "/compare", label: "方法对比", sub: "横向对比挖掘方法" },
  { to: "/research", label: "研究与稳健性", sub: "PBO/DSR、撮合、知识库、队列" },
]

/**
 * 全局命令面板（⌘K / Ctrl+K）：
 * 快速跳转页面、检索算子/字段/示例，选中后直接带入表达式实验室。
 */
export function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const nav = useNavigate()
  const [query, setQuery] = React.useState("")
  const [active, setActive] = React.useState(0)
  const [catalog, setCatalog] = React.useState<Catalog | null>(null)
  const inputRef = React.useRef<HTMLInputElement>(null)
  const listRef = React.useRef<HTMLDivElement>(null)

  React.useEffect(() => {
    if (!open) return
    setQuery("")
    setActive(0)
    const t = window.setTimeout(() => inputRef.current?.focus(), 0)
    if (!catalog) api.catalog().then(setCatalog).catch(() => {})
    return () => window.clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const entries = React.useMemo<Entry[]>(() => {
    const out: Entry[] = PAGES.map((p) => ({
      id: `page:${p.to}`,
      group: "页面",
      label: p.label,
      hint: p.sub,
      icon: PAGE_ICONS[p.to],
      run: () => nav(p.to),
    }))
    if (catalog) {
      catalog.operators.forEach((op) => out.push({
        id: `op:${op.name}`,
        group: "算子",
        label: op.name,
        hint: `${op.desc || op.kind} · 点击插入表达式实验室`,
        icon: Braces,
        run: () => nav("/expression", { state: { append: op.name } }),
      }))
      catalog.features.forEach((f) => out.push({
        id: `feat:${f.name}`,
        group: "字段",
        label: f.name,
        hint: `${f.desc} · 点击插入表达式实验室`,
        icon: FileText,
        run: () => nav("/expression", { state: { append: f.name } }),
      }))
      catalog.expression_presets.forEach((p) => out.push({
        id: `preset:${p.name}`,
        group: "示例表达式",
        label: p.name,
        hint: p.expr,
        icon: Braces,
        run: () => nav("/expression", { state: { expression: p.expr } }),
      }))
    }
    return out
  }, [catalog, nav])

  const filtered = React.useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return entries.slice(0, 12)
    return entries
      .filter((e) => `${e.label} ${e.hint || ""}`.toLowerCase().includes(q))
      .slice(0, 30)
  }, [entries, query])

  React.useEffect(() => { setActive(0) }, [query])

  React.useEffect(() => {
    if (!open) return
    const el = listRef.current?.querySelector<HTMLElement>(`[data-idx="${active}"]`)
    if (el && typeof el.scrollIntoView === "function") el.scrollIntoView({ block: "nearest" })
  }, [active, open])

  const choose = (entry: Entry | undefined) => {
    if (!entry) return
    entry.run()
    onOpenChange(false)
    if (entry.id.startsWith("op:") || entry.id.startsWith("feat:")) {
      toast.info("已插入到表达式编辑器", entry.label)
    }
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault()
      setActive((i) => Math.min(i + 1, filtered.length - 1))
    } else if (e.key === "ArrowUp") {
      e.preventDefault()
      setActive((i) => Math.max(i - 1, 0))
    } else if (e.key === "Enter") {
      e.preventDefault()
      choose(filtered[active])
    }
  }

  const groups = React.useMemo(() => {
    const map = new Map<string, { entry: Entry; idx: number }[]>()
    filtered.forEach((entry, idx) => {
      const arr = map.get(entry.group) || []
      arr.push({ entry, idx })
      map.set(entry.group, arr)
    })
    return Array.from(map.entries())
  }, [filtered])

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="top-[18%] max-w-xl translate-y-0 gap-0 overflow-hidden p-0" aria-describedby={undefined}>
        <DialogTitle className="sr-only">命令面板</DialogTitle>
        <div className="flex items-center gap-2 border-b px-3">
          <Search className="h-4 w-4 shrink-0 text-muted-foreground" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="搜索页面、算子、字段、示例表达式…"
            aria-label="搜索命令"
            className="h-11 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
          />
          <kbd className="hidden rounded border bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground sm:block">ESC</kbd>
        </div>
        <div ref={listRef} className="max-h-[360px] overflow-y-auto p-2" role="listbox" aria-label="搜索结果">
          {grouped(groups, active, choose, setActive)}
          {filtered.length === 0 && (
            <div className="py-10 text-center text-xs text-muted-foreground">
              没有匹配「{query}」的结果
            </div>
          )}
        </div>
        <div className="flex items-center justify-between border-t bg-muted/30 px-3 py-1.5 text-[10px] text-muted-foreground">
          <span className="flex items-center gap-1"><ArrowRight className="h-3 w-3" /> ↑↓ 选择</span>
          <span className="flex items-center gap-1"><CornerDownLeft className="h-3 w-3" /> 回车确认</span>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function grouped(groups: [string, { entry: Entry; idx: number }[]][], active: number, choose: (e: Entry) => void, setActive: (i: number) => void) {
  return groups.map(([group, list]) => (
    <div key={group} className="mb-1">
      <div className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">{group}</div>
      {list.map(({ entry, idx }) => {
        const Icon = entry.icon
        return (
          <button
            key={entry.id}
            type="button"
            role="option"
            aria-selected={idx === active}
            data-idx={idx}
            onMouseEnter={() => setActive(idx)}
            onClick={() => choose(entry)}
            className={cn(
              "flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm transition-colors",
              idx === active ? "bg-primary/10 text-primary" : "hover:bg-muted"
            )}
          >
            {Icon && <Icon className="h-4 w-4 shrink-0 opacity-70" />}
            <span className="min-w-0 flex-1 truncate font-medium">{entry.label}</span>
            {entry.hint && <span className="hidden max-w-[55%] truncate text-[11px] text-muted-foreground sm:block">{entry.hint}</span>}
          </button>
        )
      })}
    </div>
  ))
}
