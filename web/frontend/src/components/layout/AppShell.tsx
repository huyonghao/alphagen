import * as React from "react"
import { NavLink, useLocation, useNavigate } from "react-router-dom"
import {
  LayoutDashboard, FlaskConical, Braces, Layers3, Database,
  LineChart, GitCompareArrows, Settings2, ShieldCheck, ChevronLeft, PanelLeft,
  Search, Bell, ExternalLink, CircleHelp, Activity, Zap, Keyboard, RefreshCw, X,
} from "lucide-react"
import { cn, isPageVisible } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog"
import { CommandPalette } from "@/components/CommandPalette"
import { ToastViewport } from "@/components/Toast"
import { api } from "@/lib/api"

// 侧边栏按「架构闭环」顺序组织：入口总览 + 一条从数据到验证的工作流链路。
// step 表示闭环中的执行顺序；flow 为该阶段的简要说明。
const NAV = [
  { group: "工作台 · 入口", items: [
    { to: "/", label: "总览", icon: LayoutDashboard, sub: "全局状态与近期活动" },
    { to: "/research", label: "研究与稳健性", icon: ShieldCheck, sub: "PBO/DSR、撮合与冲击标定、知识库、数据治理、异步队列" },
  ]},
  { group: "挖掘闭环 · 数据 → 配置 → 挖掘 → 评估 → 验证 ↺", items: [
    { to: "/data",       label: "数据管理",     icon: Database,         step: 1, sub: "① 准备数据：上传 / 生成 / 预览 OHLCV" },
    { to: "/settings",   label: "全局配置",     icon: Settings2,        step: 2, sub: "② 设定参数：算子、常数、环境与依赖" },
    { to: "/mining",     label: "因子挖掘",     icon: FlaskConical,     step: 3, sub: "③ 启动训练：选择算法并配置超参" },
    { to: "/pool",       label: "因子池",       icon: Layers3,          step: 4, sub: "④ 查看产出：因子、权重与 IC 表现" },
    { to: "/expression", label: "表达式实验室", icon: Braces,           step: 5, sub: "⑤ 评估因子：编写 / 校验 / 实时 IC 分析" },
    { to: "/backtest",   label: "策略回测",     icon: LineChart,        step: 6, sub: "⑥ 验证有效性：用因子运行策略回测" },
    { to: "/compare",    label: "方法对比",     icon: GitCompareArrows, step: 7, sub: "⑦ 横向对比：挖掘方法的特性与表现" },
  ]},
]

const TITLES: Record<string, { title: string; sub: string }> = {
  "/": { title: "总览", sub: "因子挖掘平台运行状况与近期活动" },
  "/data": { title: "数据管理 · ① 准备", sub: "上传、生成与预览 OHLCV 数据" },
  "/settings": { title: "全局配置 · ② 设定", sub: "全局参数、依赖与运行环境" },
  "/mining": { title: "因子挖掘 · ③ 训练", sub: "配置算法与参数，启动训练任务" },
  "/pool": { title: "因子池 · ④ 产出", sub: "查看挖掘出的因子、权重与 IC 表现" },
  "/expression": { title: "表达式实验室 · ⑤ 评估", sub: "编写、校验并实时评估 Alpha 表达式" },
  "/backtest": { title: "策略回测 · ⑥ 验证", sub: "用选中的因子运行策略回测" },
  "/compare": { title: "方法对比 · ⑦ 对比", sub: "3 挖掘方法 + 2 基线的特性与表现对比" },
  "/research": { title: "研究与稳健性", sub: "过拟合检验、撮合模拟、因子知识库、公司行为/股票池与异步队列" },
}

const COLLAPSE_KEY = "alphagen.sidebar.collapsed"

export function AppShell({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = React.useState<boolean>(() => {
    try { return localStorage.getItem(COLLAPSE_KEY) === "1" } catch { return false }
  })
  const [mobileOpen, setMobileOpen] = React.useState(false)
  const [paletteOpen, setPaletteOpen] = React.useState(false)
  const [helpOpen, setHelpOpen] = React.useState(false)
  const [notifOpen, setNotifOpen] = React.useState(false)
  const [tasks, setTasks] = React.useState<any[]>([])
  const loc = useLocation()
  const meta = TITLES[loc.pathname] || TITLES["/"]
  const nav = useNavigate()

  const toggleCollapsed = () => setCollapsed((c) => {
    const next = !c
    try { localStorage.setItem(COLLAPSE_KEY, next ? "1" : "0") } catch {}
    return next
  })

  // 全局快捷键：⌘K / Ctrl+K 打开命令面板
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault()
        setPaletteOpen((v) => !v)
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [])

  // 移动端抽屉：Esc 关闭
  React.useEffect(() => {
    if (!mobileOpen) return
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setMobileOpen(false) }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [mobileOpen])

  const tasksInFlight = React.useRef(false)
  const refreshTasks = React.useCallback(() => {
    if (tasksInFlight.current || !isPageVisible()) return
    tasksInFlight.current = true
    api.trainList()
      .then((d) => setTasks(d.items || []))
      .catch(() => {})
      .finally(() => { tasksInFlight.current = false })
  }, [])

  React.useEffect(() => {
    refreshTasks()
    const id = window.setInterval(refreshTasks, 30000)
    const onVisible = () => { if (isPageVisible()) refreshTasks() }
    document.addEventListener("visibilitychange", onVisible)
    return () => { window.clearInterval(id); document.removeEventListener("visibilitychange", onVisible) }
  }, [refreshTasks])

  const activeTasks = tasks.filter((t) => t.status === "running" || t.status === "queued")
  const failedTasks = tasks.filter((t) => t.status === "failed")
  const alertCount = activeTasks.length + failedTasks.length

  const SidebarInner = () => (
    <div className="flex h-full flex-col bg-sidebar text-sidebar-foreground">
      {/* Logo */}
      <div className={cn("flex h-14 items-center gap-2 border-b border-sidebar-border px-4", collapsed && "justify-center px-2")}>
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-sidebar-primary text-sidebar-primary-foreground">
          <Activity className="h-5 w-5" />
        </div>
        {!collapsed && (
          <div className="flex flex-col leading-tight">
            <span className="text-sm font-semibold">AlphaGen Studio</span>
            <span className="text-[10px] text-sidebar-foreground/60">因子挖掘控制台</span>
          </div>
        )}
      </div>

      <ScrollArea className="flex-1 py-3">
        <nav className="flex flex-col gap-4 px-2">
          {NAV.map((section) => (
            <div key={section.group}>
              {!collapsed && (() => {
                const [name, flow] = section.group.split(" · ")
                return (
                  <div className="mb-1 px-2">
                    <p className="text-[10px] font-semibold uppercase tracking-wider text-sidebar-foreground/50">
                      {name}
                    </p>
                    {flow && (
                      <p className="mt-0.5 text-[9px] leading-tight tracking-wide text-sidebar-foreground/35">
                        {flow}
                      </p>
                    )}
                  </div>
                )
              })()}
              <div className="flex flex-col gap-0.5">
                {section.items.map((item) => {
                  const Icon = item.icon
                  const step = "step" in item ? (item as { step?: number }).step : undefined
                  return (
                    <NavLink
                      key={item.to}
                      to={item.to}
                      end={item.to === "/"}
                      onClick={() => setMobileOpen(false)}
                      className={({ isActive }) =>
                        cn(
                          "group flex items-center gap-3 rounded-md px-2.5 py-2 text-sm font-medium transition-colors",
                          collapsed && "justify-center px-2",
                          isActive
                            ? "bg-sidebar-accent text-sidebar-accent-foreground"
                            : "text-sidebar-foreground/70 hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground"
                        )
                      }
                      title={collapsed ? `${step ? step + ". " : ""}${item.label}` : undefined}
                    >
                      {({ isActive }) => (
                        <>
                          <Icon className="h-4 w-4 shrink-0" />
                          {!collapsed && (
                            <>
                              <span className="min-w-0 flex-1 truncate">{item.label}</span>
                              {step && (
                                <span
                                  className={cn(
                                    "flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-[10px] font-semibold tabular-nums transition-colors",
                                    isActive
                                      ? "border-sidebar-primary/60 bg-sidebar-primary/20 text-sidebar-primary"
                                      : "border-sidebar-foreground/20 text-sidebar-foreground/45 group-hover:border-sidebar-foreground/40 group-hover:text-sidebar-foreground/70"
                                  )}
                                >
                                  {step}
                                </span>
                              )}
                            </>
                          )}
                        </>
                      )}
                    </NavLink>
                  )
                })}
              </div>
            </div>
          ))}
        </nav>
      </ScrollArea>

      {/* 底部用户卡片 */}
      <div className="border-t border-sidebar-border p-3">
        {!collapsed ? (
          <div className="flex items-center gap-2 rounded-md bg-sidebar-accent/50 p-2">
            <div className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-violet-500 to-blue-500 text-xs font-bold text-white">
              AG
            </div>
            <div className="min-w-0 flex-1 leading-tight">
              <p className="truncate text-xs font-semibold">huyonghao</p>
              <p className="truncate text-[10px] text-sidebar-foreground/60">fork · master</p>
            </div>
            <a href="https://github.com/huyonghao/alphagen" target="_blank" rel="noreferrer">
              <ExternalLink className="h-4 w-4 text-sidebar-foreground/60 hover:text-sidebar-foreground" />
            </a>
          </div>
        ) : (
          <div className="flex justify-center">
            <div className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-violet-500 to-blue-500 text-xs font-bold text-white">AG</div>
          </div>
        )}
      </div>
    </div>
  )

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      {/* 桌面侧边栏 */}
      <aside className={cn("hidden shrink-0 border-r border-sidebar-border transition-all md:block", collapsed ? "w-16" : "w-60")}>
        <SidebarInner />
      </aside>

      {/* 移动端抽屉 */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 md:hidden" role="dialog" aria-modal="true" aria-label="导航菜单">
          <div className="absolute inset-0 bg-black/50" onClick={() => setMobileOpen(false)} />
          <aside className="absolute left-0 top-0 h-full w-60 shadow-xl">
            <SidebarInner />
            <button
              type="button"
              aria-label="关闭导航菜单"
              onClick={() => setMobileOpen(false)}
              className="absolute right-2 top-3 rounded-md p-1.5 text-sidebar-foreground/70 hover:bg-sidebar-accent"
            >
              <X className="h-4 w-4" />
            </button>
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Header */}
        <header className="flex h-14 shrink-0 items-center gap-3 border-b px-4">
          <Button variant="ghost" size="icon" className="md:hidden" onClick={() => setMobileOpen(true)} aria-label="打开导航菜单">
            <PanelLeft className="h-5 w-5" />
          </Button>
          <Button
            variant="ghost" size="icon" className="hidden md:inline-flex" onClick={toggleCollapsed}
            aria-label={collapsed ? "展开侧边栏" : "收起侧边栏"}
            title={collapsed ? "展开侧边栏" : "收起侧边栏"}
          >
            {collapsed ? <PanelLeft className="h-5 w-5" /> : <ChevronLeft className="h-5 w-5" />}
          </Button>
          <div className="min-w-0">
            <h1 className="truncate text-base font-semibold">{meta.title}</h1>
            <p className="hidden truncate text-xs text-muted-foreground sm:block">{meta.sub}</p>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="hidden items-center gap-2 rounded-md border bg-muted/40 px-2.5 py-1.5 text-xs text-muted-foreground transition-colors hover:bg-muted lg:flex"
              aria-label="打开命令面板"
            >
              <Search className="h-3.5 w-3.5" />
              <span>搜索页面、算子、表达式…</span>
              <kbd className="ml-2 rounded border bg-background px-1 font-mono text-[10px]">⌘K</kbd>
            </button>
            <Button variant="ghost" size="icon" className="lg:hidden" onClick={() => setPaletteOpen(true)} aria-label="搜索">
              <Search className="h-4 w-4" />
            </Button>
            <Badge variant="info" className="hidden gap-1 sm:inline-flex">
              <Zap className="h-3 w-3" /> 3 挖掘 + 2 基线 · 双口径
            </Badge>
            <div className="relative">
              <Button
                variant="ghost" size="icon" onClick={() => setNotifOpen((v) => !v)}
                aria-label={alertCount ? `任务提醒（${alertCount} 条）` : "任务提醒"}
                aria-expanded={notifOpen}
              >
                <Bell className="h-4 w-4" />
                {alertCount > 0 && (
                  <span className="absolute right-1.5 top-1.5 flex h-2 w-2">
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-sky-400 opacity-60" />
                    <span className="relative inline-flex h-2 w-2 rounded-full bg-sky-500" />
                  </span>
                )}
              </Button>
              {notifOpen && (
                <>
                  <div className="fixed inset-0 z-40" onClick={() => setNotifOpen(false)} aria-hidden="true" />
                  <div className="absolute right-0 top-11 z-50 w-80 rounded-lg border bg-card p-2 shadow-lg" role="dialog" aria-label="任务提醒">
                    <div className="flex items-center justify-between px-2 py-1.5">
                      <span className="text-xs font-semibold">任务提醒</span>
                      <button onClick={refreshTasks} className="rounded p-1 text-muted-foreground hover:bg-muted" aria-label="刷新任务">
                        <RefreshCw className="h-3.5 w-3.5" />
                      </button>
                    </div>
                    {tasks.length === 0 ? (
                      <p className="px-2 py-6 text-center text-xs text-muted-foreground">暂无任务记录</p>
                    ) : (
                      <div className="max-h-72 space-y-1 overflow-y-auto">
                        {tasks.slice(0, 6).map((t) => (
                          <button
                            key={t.id}
                            onClick={() => { setNotifOpen(false); nav("/mining") }}
                            className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left hover:bg-muted"
                          >
                            <span className={cn(
                              "h-1.5 w-1.5 shrink-0 rounded-full",
                              t.status === "running" ? "bg-sky-500" :
                              t.status === "failed" ? "bg-red-500" :
                              t.status === "queued" ? "bg-amber-500" : "bg-muted-foreground/40"
                            )} />
                            <span className="min-w-0 flex-1">
                              <span className="block truncate text-xs font-medium">{t.method_name}</span>
                              <span className="block truncate font-mono text-[10px] text-muted-foreground">{t.id}</span>
                            </span>
                            <span className="shrink-0 text-[10px] text-muted-foreground">
                              {t.status === "running" || t.status === "queued" ? `${t.progress ?? 0}%` : t.status}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                    <button
                      onClick={() => { setNotifOpen(false); nav("/mining") }}
                      className="mt-1 w-full rounded-md border py-1.5 text-xs text-muted-foreground hover:bg-muted"
                    >
                      前往任务监控
                    </button>
                  </div>
                </>
              )}
            </div>
            <Button variant="ghost" size="icon" onClick={() => setHelpOpen(true)} aria-label="快捷键与帮助" title="快捷键与帮助">
              <CircleHelp className="h-4 w-4" />
            </Button>
          </div>
        </header>

        <main className="flex-1 overflow-auto">
          <div className="mx-auto w-full max-w-[1500px] p-4 md:p-6">{children}</div>
        </main>
      </div>

      <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
      <Dialog open={helpOpen} onOpenChange={setHelpOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-base"><Keyboard className="h-4 w-4" /> 快捷键与操作提示</DialogTitle>
            <DialogDescription>常用操作可脱离鼠标完成，表单内容在页面切换后仍会保留。</DialogDescription>
          </DialogHeader>
          <div className="space-y-2 text-xs">
            {[
              ["⌘K / Ctrl+K", "打开命令面板：搜索页面、算子、字段与示例表达式"],
              ["↑ / ↓ / Enter", "在命令面板中选择并确认"],
              ["⌘Enter / Ctrl+Enter", "在表达式页运行评估、回测页运行回测"],
              ["Esc", "关闭弹窗、命令面板或移动端导航抽屉"],
              ["点击算子 / 字段", "在表达式实验室中光标处插入，或从命令面板直接带入"],
            ].map(([key, desc]) => (
              <div key={key} className="flex items-start gap-3 rounded-md border p-2">
                <kbd className="shrink-0 rounded border bg-muted px-1.5 py-0.5 font-mono text-[10px]">{key}</kbd>
                <span className="text-muted-foreground">{desc}</span>
              </div>
            ))}
            <p className="pt-2 text-[11px] leading-relaxed text-muted-foreground">
              侧边栏按「数据 → 配置 → 挖掘 → 产出 → 评估 → 回测 → 对比」闭环排列；右上角铃铛可查看训练任务动态。
            </p>
            <a
              href={`/guide${new URLSearchParams(window.location.search).get("sharecode") ? `?sharecode=${encodeURIComponent(new URLSearchParams(window.location.search).get("sharecode")!)}` : ""}`}
              target="_blank"
              rel="noreferrer"
              className="mt-3 flex items-center justify-between gap-2 rounded-md border border-primary/30 bg-primary/5 px-3 py-2.5 text-xs font-medium text-primary transition-colors hover:bg-primary/10"
            >
              <span className="flex items-center gap-2"><CircleHelp className="h-4 w-4" /> 打开《新手完全指南》说明书</span>
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
            <p className="pt-1 text-[10px] leading-relaxed text-muted-foreground">
              说明书覆盖全部 9 个页面的每个控件、用途与原理；在新标签页打开，不影响当前操作。
            </p>
          </div>
        </DialogContent>
      </Dialog>
      <ToastViewport />
    </div>
  )
}
