import * as React from "react"
import {
  Play, Square, Terminal, Copy, Check, Loader2, ChevronDown, ChevronUp,
  Info, RefreshCw, CircleDot, Download,
} from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Progress } from "@/components/ui/progress"
import { ScrollArea } from "@/components/ui/scroll-area"
import { cn, isPageVisible } from "@/lib/utils"
import { api, type Catalog, type MethodDef } from "@/lib/api"
import { ParamControl, JsonBlock } from "@/components/ParamControls"
import { ConfirmDialog } from "@/components/ConfirmDialog"
import { toast } from "@/components/Toast"
import { usePersistentState } from "@/lib/usePersistentState"

const STATUS: Record<string, { label: string; variant: any }> = {
  done: { label: "已完成", variant: "success" },
  running: { label: "运行中", variant: "info" },
  queued: { label: "排队中", variant: "warning" },
  failed: { label: "失败", variant: "destructive" },
  stopped: { label: "已停止", variant: "secondary" },
  interrupted: { label: "已中断", variant: "secondary" },
}

export default function Mining() {
  const [catalog, setCatalog] = React.useState<Catalog | null>(null)
  const [methodKey, setMethodKey] = usePersistentState<string>("mining.method", "single_asset_rl")
  const [values, setValues] = usePersistentState<Record<string, any>>("mining.values", {})
  const [command, setCommand] = React.useState("")
  const [tasks, setTasks] = React.useState<any[]>([])
  const [activeTask, setActiveTask] = React.useState<string | null>(null)
  const [taskDetail, setTaskDetail] = React.useState<any>(null)
  const [starting, setStarting] = React.useState(false)
  const [copied, setCopied] = React.useState(false)
  const [dataFiles, setDataFiles] = React.useState<string[]>([])
  const [showAdvanced, setShowAdvanced] = usePersistentState<boolean>("mining.showAdvanced", false)
  const [confirmStop, setConfirmStop] = React.useState(false)
  const prevStatusRef = React.useRef<string | null>(null)

  const method = catalog?.methods.find((m) => m.key === methodKey)

  React.useEffect(() => {
    api.catalog().then((c) => {
      setCatalog(c)
      // 还原上次选择的方法与参数草稿；已不存在的键回退到默认值
      const restoredKey = c.methods.some((m: MethodDef) => m.key === methodKey) ? methodKey : c.methods[0]?.key
      if (restoredKey) {
        setMethodKey(restoredKey)
        const m: MethodDef = c.methods.find((x: MethodDef) => x.key === restoredKey) || c.methods[0]
        const merged: Record<string, any> = {}
        m.params.forEach((p: any) => { merged[p.key] = values[p.key] !== undefined ? values[p.key] : p.default })
        setValues(merged)
      }
    }).catch((e) => toast.error("目录加载失败", e?.message))
    refreshTasks()
    api.dataList().then((d) => setDataFiles((d.items || []).map((i: any) => i.name))).catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 轮询活动任务：仅在运行中/排队中持续轮询，结束后停止并提示
  React.useEffect(() => {
    if (!activeTask) return
    let stopped = false
    let inFlight = false
    const poll = () => {
      if (inFlight || !isPageVisible()) return
      inFlight = true
      api.trainStatus(activeTask).then((d) => {
        if (stopped) return
        setTaskDetail(d)
        const prev = prevStatusRef.current
        if (prev && (prev === "running" || prev === "queued") && !["running", "queued"].includes(d.status)) {
          if (d.status === "done") toast.success("训练任务已完成", `${d.method_name || d.method || ""} · 可前往因子池查看产出`)
          else if (d.status === "failed") toast.error("训练任务失败", d.error || "请查看日志")
          else if (d.status === "stopped") toast.info("训练任务已停止")
          refreshTasks()
        }
        prevStatusRef.current = d.status
      }).catch(() => {}).finally(() => { inFlight = false })
    }
    poll()
    const terminal = taskDetail && !["running", "queued"].includes(taskDetail.status)
    if (terminal) return () => { stopped = true }
    const id = setInterval(poll, 1500)
    return () => { stopped = true; clearInterval(id) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTask, taskDetail?.status])

  function selectTask(id: string) {
    prevStatusRef.current = null
    setTaskDetail(null)
    setActiveTask(id)
  }

  function initValues(m: MethodDef) {
    const v: Record<string, any> = {}
    m.params.forEach((p) => { v[p.key] = p.default })
    setValues(v)
    setCommand("")
  }

  function selectMethod(key: string) {
    const m = catalog?.methods.find((x) => x.key === key)
    if (m) { setMethodKey(key); initValues(m) }
  }

  function refreshTasks() {
    api.trainList().then((d) => setTasks(d.items || [])).catch(() => {})
  }

  // 存在运行中/排队任务时自动刷新任务列表
  const hasActiveTask = tasks.some((t) => t.status === "running" || t.status === "queued")
  React.useEffect(() => {
    if (!hasActiveTask) return
    const id = window.setInterval(() => {
      if (!isPageVisible()) return
      api.trainList().then((d) => setTasks(d.items || [])).catch(() => {})
    }, 4000)
    const onVisible = () => { if (isPageVisible()) api.trainList().then((d) => setTasks(d.items || [])).catch(() => {}) }
    document.addEventListener("visibilitychange", onVisible)
    return () => { window.clearInterval(id); document.removeEventListener("visibilitychange", onVisible) }
  }, [hasActiveTask])

  function setValue(key: string, val: any) {
    setValues((v) => ({ ...v, [key]: val }))
    // 参数变更后旧预览命令已失效，清空避免误读为当前参数对应的命令
    setCommand("")
  }

  async function dryRun() {
    try {
      const d = await api.trainStart({ method: methodKey, params: values, dry_run: true })
      setCommand(d.command)
    } catch (e: any) {
      toast.error("预览命令失败", e?.message || String(e))
    }
  }

  async function start() {
    setStarting(true)
    try {
      const d = await api.trainStart({ method: methodKey, params: values, dry_run: false })
      setCommand(d.command)
      prevStatusRef.current = null
      setTaskDetail(null)
      setActiveTask(d.task_id)
      refreshTasks()
      toast.success("训练任务已启动", d.task_id)
    } catch (e: any) {
      toast.error("启动训练失败", e?.message || String(e))
    } finally {
      setStarting(false)
    }
  }

  async function stop(id: string) {
    try {
      await api.trainStop(id)
      setConfirmStop(false)
      refreshTasks()
      if (activeTask === id) {
        const d = await api.trainStatus(id); setTaskDetail(d)
      }
      toast.info("已发送停止指令", id)
    } catch (e: any) {
      toast.error("停止任务失败", e?.message || String(e))
    }
  }

  function copy(cmd: string) {
    navigator.clipboard?.writeText(cmd)
    setCopied(true)
    toast.success("命令已复制")
    setTimeout(() => setCopied(false), 1500)
  }

  return (
    <div className="grid gap-4 lg:grid-cols-12">
      {/* 左侧：配置 */}
      <div className="space-y-4 lg:col-span-7">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">选择方法</CardTitle>
            <CardDescription>
              共 5 种方法，明确分两类：<b>挖掘方法</b>自动产出新因子表达式；<b>基线方法</b>仅供对照、不挖新因子。
              全部支持单标的 + 横截面双口径（CSV/Parquet，无需 Qlib）。
            </CardDescription>
          </CardHeader>
          <CardContent>
            {(["mining", "baseline"] as const).map((cat) => {
              const group = catalog?.methods.filter((m) => m.category === cat) ?? []
              if (!group.length) return null
              const isMining = cat === "mining"
              return (
                <div key={cat} className={isMining ? "" : "mt-4"}>
                  <div className="mb-2 flex flex-wrap items-center gap-2">
                    <Badge variant={isMining ? "info" : "secondary"} className="text-[10px]">
                      {isMining ? "挖掘方法" : "基线方法"}
                    </Badge>
                    <span className="text-[11px] text-muted-foreground">
                      {isMining
                        ? "自动搜索新因子表达式，是平台的主体能力"
                        : "固定/朴素对照，不产生新因子；用于判断挖掘是否真的更有效"}
                    </span>
                  </div>
                  <Tabs value={methodKey} onValueChange={selectMethod}>
                    <TabsList className="grid h-auto w-full grid-cols-2 gap-1 sm:grid-cols-3">
                      {group.map((m) => (
                        <TabsTrigger key={m.key} value={m.key} className="justify-start gap-2 py-2">
                          <span className="h-2 w-2 rounded-full" style={{ background: m.color }} />
                          <span className="truncate">{m.name}</span>
                        </TabsTrigger>
                      ))}
                    </TabsList>
                  </Tabs>
                </div>
              )
            })}
            {method && (
              <div className="mt-4 flex gap-2 rounded-lg border bg-muted/30 p-3">
                <Info className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
                <div className="text-xs leading-relaxed text-muted-foreground">
                  <Badge variant={method.category === "baseline" ? "secondary" : "info"} className="mb-1 text-[10px]">
                    {method.category === "baseline" ? "基线 · 不挖新因子" : "挖掘 · 产出新表达式"}
                  </Badge>
                  <span className="block">{method.desc}</span>
                  <span className="mt-1 block font-mono text-[10px]">入口: {method.entry}</span>
                </div>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle className="text-base">参数配置</CardTitle>
              <CardDescription>所有选项均映射自后端脚本</CardDescription>
            </div>
            {method && (
              <div className="flex items-center gap-1.5">
                <Badge variant="outline">{method.params.length} 个参数</Badge>
                <Button
                  variant="ghost" size="sm" className="h-7 px-2 text-[11px]"
                  onClick={() => {
                    if (!method) return
                    initValues(method)
                    toast.info("已重置参数为默认值")
                  }}
                >重置默认</Button>
              </div>
            )}
          </CardHeader>
          <CardContent className="space-y-5">
            {method?.params.map((p) => {
              const basicKeys = ["data", "target_horizon", "pool_capacity", "steps", "instruments", "pool_size", "n_updates", "population_size", "generations", "n_samples", "policy", "n_layers", "d_model", "dropout"]
              const advanced = !basicKeys.includes(p.key)
              if (advanced && !showAdvanced) return null
              // showWhen: 依赖其他参数取值才显示（如注意力头数仅 transformer/decoder 显示）
              if (p.showWhen) {
                const visible = Object.entries(p.showWhen).every(([k, allowed]) =>
                  (allowed as any[]).includes(values[k]))
                if (!visible) return null
              }
              return <ParamControl key={p.key} param={p} value={values[p.key]} files={dataFiles} onChange={(v) => setValue(p.key, v)} />
            })}
            <button
              onClick={() => setShowAdvanced((s) => !s)}
              className="flex w-full items-center justify-center gap-1 rounded-md py-2 text-xs text-muted-foreground hover:bg-muted"
            >
              {showAdvanced ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              {showAdvanced ? "收起高级参数" : "展开全部高级参数"}
            </button>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">执行命令</CardTitle>
            <CardDescription>先预览命令，确认无误后启动</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="relative rounded-lg bg-zinc-950 p-4">
              <code className="block whitespace-pre-wrap break-all font-mono text-xs leading-relaxed text-zinc-100">
                {command || "点击「预览命令」生成，或直接「启动训练」"}
              </code>
              {command && (
                <button onClick={() => copy(command)} aria-label="复制命令" title="复制命令" className="absolute right-3 top-3 rounded bg-zinc-800 p-1.5 text-zinc-300 hover:bg-zinc-700">
                  {copied ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Copy className="h-3.5 w-3.5" />}
                </button>
              )}
            </div>
            <div className="flex gap-2">
              <Button variant="outline" onClick={dryRun} className="flex-1"><Terminal className="h-4 w-4" /> 预览命令</Button>
              <Button onClick={start} disabled={starting} className="flex-1">
                {starting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />} 启动训练
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* 右侧：任务 */}
      <div className="space-y-4 lg:col-span-5">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle className="text-base">任务监控</CardTitle>
            <Button variant="ghost" size="icon" onClick={refreshTasks} aria-label="刷新任务列表" title="刷新任务列表"><RefreshCw className="h-4 w-4" /></Button>
          </CardHeader>
          <CardContent className="space-y-3">
            {activeTask && taskDetail && (
              <div className="rounded-lg border-2 border-primary/20 bg-primary/5 p-4">
                <div className="mb-2 flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <CircleDot className={cn("h-4 w-4", taskDetail.status === "running" && "animate-pulse-dot text-sky-500")} />
                    <span className="text-sm font-semibold">{taskDetail.method_name}</span>
                  </div>
                  <Badge variant={STATUS[taskDetail.status]?.variant}>{STATUS[taskDetail.status]?.label}</Badge>
                </div>
                <Progress value={taskDetail.progress} className="h-2" />
                <div className="mt-1.5 flex justify-between text-[10px] text-muted-foreground">
                  <span>进度</span><span>{taskDetail.progress}%</span>
                </div>
                <div className="mt-3 flex gap-2">
                  {(taskDetail.status === "running" || taskDetail.status === "queued") && (
                    <Button size="sm" variant="destructive" onClick={() => setConfirmStop(true)}><Square className="h-3.5 w-3.5" /> 停止</Button>
                  )}
                </div>
                <LogViewer detail={taskDetail} />
                <TaskOutput detail={taskDetail} />
              </div>
            )}
            {tasks.length === 0 && !activeTask && (
              <div className="py-8 text-center text-sm text-muted-foreground">暂无任务记录</div>
            )}
            <div className="space-y-2">
              {tasks.map((t) => (
                <button
                  key={t.id}
                  onClick={() => selectTask(t.id)}
                  className={cn("flex w-full items-center gap-2 rounded-lg border p-2.5 text-left hover:bg-muted/50", activeTask === t.id && "border-primary/40")}
                >
                  <Badge variant={STATUS[t.status]?.variant} className="shrink-0">{STATUS[t.status]?.label}</Badge>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-xs font-medium">{t.method_name}</p>
                    <p className="truncate font-mono text-[10px] text-muted-foreground">{t.id}</p>
                  </div>
                  <span className="text-[10px] text-muted-foreground">{t.progress}%</span>
                </button>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>
      <ConfirmDialog
        open={confirmStop}
        title="停止训练任务"
        description={`确定停止任务 ${activeTask || ""}？已产生的日志与中间产物会保留，但本次训练不会产出最终因子池。`}
        confirmLabel="确认停止"
        destructive
        onCancel={() => setConfirmStop(false)}
        onConfirm={async () => { if (activeTask) await stop(activeTask) }}
      />
    </div>
  )
}

// 结构化日志按级别着色：ERROR 红 / WARN 琥珀 / OK 绿 / INFO 天蓝 / RAW 灰
export const LOG_LEVEL_STYLE: Record<string, string> = {
  ERROR: "text-red-400",
  WARN: "text-amber-400",
  OK: "text-emerald-400",
  INFO: "text-sky-300",
  RAW: "text-zinc-400",
}

export function LogViewer({ detail }: { detail: any }) {
  const endRef = React.useRef<HTMLDivElement>(null)
  const [downloading, setDownloading] = React.useState(false)

  // log_entries 是后端结构化条目；旧任务/兼容回退到原始 log 字符串数组
  const entries: any[] = detail?.log_entries || []
  const rawLines: string[] = detail?.log || []
  const hasStructured = entries.length > 0

  React.useEffect(() => {
    const el = endRef.current as (HTMLDivElement & { scrollIntoView?: (a?: any) => void }) | null
    if (el && typeof el.scrollIntoView === "function") el.scrollIntoView({ block: "end" })
  }, [detail?.log_entries?.length, detail?.log?.length])

  async function download() {
    if (!detail?.id) return
    setDownloading(true)
    try {
      const text = await api.trainLog(detail.id)
      const blob = new Blob([text], { type: "text/plain;charset=utf-8" })
      const url = URL.createObjectURL(blob)
      const a = document.createElement("a")
      a.href = url
      a.download = `${detail.id}.log`
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
    } finally {
      setDownloading(false)
    }
  }

  return (
    <div className="mt-3 rounded-md bg-zinc-950 p-3">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-[10px] font-medium text-zinc-400">
          实时日志{hasStructured ? ` · ${entries.length} 条` : ""}
        </span>
        <button
          onClick={download}
          disabled={downloading}
          className="flex items-center gap-1 rounded bg-zinc-800 px-2 py-1 text-[10px] text-zinc-300 hover:bg-zinc-700 disabled:opacity-50"
          title="下载完整 .log"
        >
          <Download className="h-3 w-3" /> {downloading ? "下载中" : "下载日志"}
        </button>
      </div>
      <ScrollArea className="h-52">
        <div className="space-y-0.5 font-mono text-[10px] leading-relaxed">
          {hasStructured ? (
            entries.map((e, i) => (
              <div key={i} className="flex gap-1.5 whitespace-pre-wrap break-all">
                {e.ts && <span className="shrink-0 text-zinc-600">{e.ts.slice(11, 23)}</span>}
                <span className={`shrink-0 font-semibold ${LOG_LEVEL_STYLE[e.level] || "text-zinc-400"}`}>
                  [{e.level}]
                </span>
                {e.stage && <span className="shrink-0 text-violet-400">[{e.stage}]</span>}
                <span className={LOG_LEVEL_STYLE[e.level] || "text-zinc-300"}>{e.msg}</span>
                {e.elapsed_ms != null && <span className="shrink-0 text-zinc-600">+{Math.round(e.elapsed_ms)}ms</span>}
              </div>
            ))
          ) : (
            rawLines.map((line, i) => (
              <div key={i} className="whitespace-pre-wrap break-all text-zinc-300">{line}</div>
            ))
          )}
          {!hasStructured && rawLines.length === 0 && (
            <div className="text-zinc-500">等待日志输出…</div>
          )}
          <div ref={endRef} />
        </div>
      </ScrollArea>
    </div>
  )
}

/** 任务全量输出：展示后端任务字典中的元数据、参数、错误与 [RESULT_JSON] 解析结果。 */
export function TaskOutput({ detail }: { detail: any }) {
  if (!detail) return null
  const meta: [string, any][] = [
    ["任务 ID", detail.id],
    ["方法", detail.method],
    ["状态", detail.status],
    ["退出码", detail.returncode ?? "—"],
    ["错误", detail.error || "—"],
    ["结果解析错误", detail.result_parse_error || "—"],
    ["创建时间", detail.created_at || "—"],
    ["开始时间", detail.started_at || "—"],
    ["结束时间", detail.finished_at || "—"],
    ["超时标记", detail.timed_out ? `是（${detail.timeout_seconds ?? "?"}s）` : "否"],
    ["日志截断", detail.log_truncated ? "是" : "否"],
    ["日志字节数", detail.log_bytes ?? "—"],
    ["并发上限", detail.resource_limits?.max_concurrent_tasks ?? "—"],
    ["运行时限(s)", detail.resource_limits?.timeout_seconds ?? "—"],
  ]
  const result = detail.result
  return (
    <div className="mt-3 space-y-2">
      <div className="grid gap-2 sm:grid-cols-2">
        {meta.map(([label, value]) => (
          <div key={label} className="rounded border bg-muted/30 px-2 py-1 text-[10px]">
            <span className="text-muted-foreground">{label}：</span>
            <span className="font-mono break-all">{String(value ?? "—")}</span>
          </div>
        ))}
      </div>
      {result && (
        <div className="rounded-md border p-2">
          <div className="mb-1 text-[11px] font-medium">任务结果（[RESULT_JSON]）</div>
          <div className="grid gap-1 sm:grid-cols-3">
            {Object.entries(result).filter(([, v]) => v === null || ["string", "number", "boolean"].includes(typeof v)).map(([k, v]) => (
              <div key={k} className="rounded bg-muted/40 px-2 py-1 text-[10px]">
                <span className="text-muted-foreground">{k}：</span>
                <span className="font-mono break-all">{String(v)}</span>
              </div>
            ))}
          </div>
          <JsonBlock value={result} title="结果完整 JSON" className="mt-2 rounded bg-muted/40 p-2" />
        </div>
      )}
      <JsonBlock value={detail} title="任务完整输出 JSON" className="rounded-md bg-muted/30 p-2" />
    </div>
  )
}
