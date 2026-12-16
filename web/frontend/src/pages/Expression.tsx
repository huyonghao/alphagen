import * as React from "react"
import { useLocation, useNavigate } from "react-router-dom"
import {
  Braces, Play, Check, X, Loader2, Copy, Wand2, Info,
  TrendingUp, Activity, Sigma, Search,
} from "lucide-react"
import { AreaChart, Area, CartesianGrid, XAxis, YAxis, Tooltip, ResponsiveContainer } from "recharts"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Textarea } from "@/components/ui/textarea"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs"
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import { cn, tradingDayLabel } from "@/lib/utils"
import { api, type Catalog, type ParamDef } from "@/lib/api"
import { JsonBlock } from "@/components/ParamControls"
import { toast } from "@/components/Toast"
import { usePersistentState } from "@/lib/usePersistentState"

const OP_COLORS: Record<string, string> = {
  unary: "#7c3aed", binary: "#2563eb", rolling: "#0891b2", pair_rolling: "#ea580c",
}
const OP_LABELS: Record<string, string> = {
  unary: "一元", binary: "二元", rolling: "滚动", pair_rolling: "双序列",
}

/** 算子搜索匹配：名称、说明与中文类别统一判定；过滤与空状态提示共用，避免两者口径不一致。 */
function matchesOperator(op: { name: string; desc?: string; kind?: string }, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true
  return `${op.name} ${op.desc || ""} ${OP_LABELS[op.kind || ""] || ""}`.toLowerCase().includes(q)
}

export default function Expression() {
  const location = useLocation()
  const nav = useNavigate()
  const [catalog, setCatalog] = React.useState<Catalog | null>(null)
  const [expr, setExpr] = usePersistentState<string>("expression.expr", "Sub(Div(Ref($close,20),$close),1)")
  const [evalCfg, setEvalCfg] = usePersistentState<Record<string, any>>("expression.evalCfg", {})
  const [dataFile, setDataFile] = usePersistentState<string>("expression.dataFile", "")
  const [dataFiles, setDataFiles] = React.useState<string[]>([])
  const [parseState, setParseState] = React.useState<{ ok: boolean; msg: string } | null>(null)
  const [result, setResult] = React.useState<any>(null)
  const [evaluating, setEvaluating] = React.useState(false)
  const [copied, setCopied] = React.useState(false)
  const [opQuery, setOpQuery] = React.useState("")
  const [featQuery, setFeatQuery] = React.useState("")
  const textareaRef = React.useRef<HTMLTextAreaElement>(null)

  React.useEffect(() => {
    api.catalog().then((c) => {
      setCatalog(c)
      const cfg: Record<string, any> = {}
      ;(c.evaluate_params || []).forEach((p: ParamDef) => {
        cfg[p.key] = evalCfg[p.key] !== undefined ? evalCfg[p.key] : p.default
      })
      setEvalCfg(cfg)
    }).catch((e) => toast.error("目录加载失败", e?.message))
    // eslint-disable-next-line react-hooks/exhaustive-deps
    api.dataList().then((d) => setDataFiles((d.items || []).map((i: any) => i.name))).catch(() => {})
  }, [])

  // 在光标处插入算子/字段，自动补齐必要的空格并保持光标位置
  function insertToken(t: string) {
    const el = textareaRef.current
    const e = expr
    const start = el?.selectionStart ?? e.length
    const end = el?.selectionEnd ?? e.length
    const before = e.slice(0, start)
    const after = e.slice(end)
    const lead = before.length > 0 && !/[\s(,]$/.test(before) ? " " : ""
    const tail = after.length > 0 && !/^[\s),]/.test(after) ? " " : ""
    const insertion = lead + t + tail
    const next = before + insertion + after
    const caret = before.length + insertion.length
    setExpr(next)
    setParseState(null)
    window.requestAnimationFrame(() => {
      if (!el) return
      el.focus()
      el.setSelectionRange(caret, caret)
    })
  }

  // 支持从命令面板 / 其它页面带入表达式或追加算子、字段
  React.useEffect(() => {
    const st = location.state as { append?: string; expression?: string } | null
    if (!st) return
    if (typeof st.expression === "string" && st.expression) {
      setExpr(st.expression)
      setParseState(null)
      setResult(null)
    } else if (typeof st.append === "string" && st.append) {
      setExpr((e) => e + (e.trim() ? " " : "") + st.append)
    }
    nav(location.pathname, { replace: true, state: null })
  }, [location.state, location.pathname, nav])

  async function validate() {
    try {
      const d = await api.parse(expr)
      setParseState({ ok: d.ok, msg: d.ok ? `合法：${d.expression}` : d.error })
    } catch (e: any) {
      const msg = e?.message || String(e)
      setParseState({ ok: false, msg })
      toast.error("语法校验失败", msg)
    }
  }

  async function evaluate() {
    setEvaluating(true)
    try {
      const v = await api.parse(expr)
      setParseState({ ok: v.ok, msg: v.ok ? `合法：${v.expression}` : v.error })
      if (!v.ok) { toast.error("表达式语法不合法", v.error); return }
      const r = await api.evaluate({
        expression: expr,
        data: dataFile,
        target_horizon: Number(evalCfg.target_horizon ?? 5),
        ic_period: Number(evalCfg.ic_period ?? 20),
        max_backtrack_days: Number(evalCfg.max_backtrack_days ?? 60),
        train_end: String(evalCfg.train_end ?? ""),
      })
      setResult(r)
      if (r?.ok) toast.success("评估完成", `IC ${r.ic ?? "—"} · RankIC ${r.rank_ic ?? "—"}`)
      else toast.error("评估失败", r?.error || "后端返回 ok=false")
    } catch (e: any) {
      const msg = e?.message || String(e)
      setResult({ ok: false, error: msg })
      toast.error("评估请求失败", msg)
    } finally {
      setEvaluating(false)
    }
  }

  const series = React.useMemo(
    () => (result?.ic_series || []).map((v: number, i: number) => ({ i, ic: v })),
    [result]
  )

  return (
    <div className="grid gap-4 lg:grid-cols-12">
      {/* 左：组件库 */}
      <div className="lg:col-span-4">
        <Card className="h-full">
          <CardHeader>
            <CardTitle className="text-base">组件库</CardTitle>
            <CardDescription>点击插入到表达式（前缀语法）</CardDescription>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue="operators">
              <TabsList className="grid w-full grid-cols-3">
                <TabsTrigger value="operators" className="text-xs">算子</TabsTrigger>
                <TabsTrigger value="features" className="text-xs">字段</TabsTrigger>
                <TabsTrigger value="presets" className="text-xs">示例</TabsTrigger>
              </TabsList>

              <TabsContent value="operators" className="mt-3">
                <div className="relative mb-2">
                  <Search className="absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    className="h-8 pl-7 text-xs"
                    placeholder="搜索算子名称或说明…"
                    aria-label="搜索算子"
                    value={opQuery}
                    onChange={(e) => setOpQuery(e.target.value)}
                  />
                </div>
                <ScrollArea className="h-[380px] pr-2">
                  <div className="space-y-1">
                    {catalog?.operators
                      .filter((op) => matchesOperator(op, opQuery))
                      .map((op) => (
                      <button
                        key={op.name}
                        onClick={() => insertToken(op.name)}
                        title={op.desc}
                        className="flex w-full items-start gap-2 rounded-md border p-2 text-left hover:bg-muted/60"
                      >
                        <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full" style={{ background: OP_COLORS[op.kind] }} />
                        <span className="min-w-0 flex-1">
                          <span className="block font-mono text-xs font-semibold">{op.name}</span>
                          {op.desc && <span className="block truncate text-[10px] text-muted-foreground">{op.desc}</span>}
                        </span>
                        <Badge variant="outline" className="ml-auto shrink-0 text-[9px]">{OP_LABELS[op.kind]}·{op.arity}</Badge>
                      </button>
                    ))}
                    {(catalog?.operators || []).filter((op) => matchesOperator(op, opQuery)).length === 0 && (
                      <p className="py-6 text-center text-[11px] text-muted-foreground">没有匹配的算子</p>
                    )}
                  </div>
                </ScrollArea>
                <p className="mt-2 text-[10px] text-muted-foreground">点击算子插入到表达式光标处；颜色区分算子类别（一元 / 二元 / 滚动 / 双序列滚动）。</p>
              </TabsContent>

              <TabsContent value="features" className="mt-3">
                <div className="relative mb-2">
                  <Search className="absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    className="h-8 pl-7 text-xs"
                    placeholder="搜索字段…"
                    aria-label="搜索字段"
                    value={featQuery}
                    onChange={(e) => setFeatQuery(e.target.value)}
                  />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  {catalog?.features
                    .filter((f) => !featQuery.trim() || `${f.name} ${f.desc}`.toLowerCase().includes(featQuery.trim().toLowerCase()))
                    .map((f) => (
                    <button key={f.key} onClick={() => insertToken(f.name)} title={f.desc} className="flex items-center gap-2 rounded-md border p-2 text-left hover:bg-muted/60">
                      <span className="font-mono text-xs font-semibold">{f.name}</span>
                      <span className="ml-auto truncate text-[10px] text-muted-foreground">{f.desc}</span>
                    </button>
                  ))}
                </div>
                <Separator className="my-3" />
                <p className="mb-1 text-xs font-semibold">时间窗（d）</p>
                <div className="flex flex-wrap gap-1.5">
                  {catalog?.delta_times.map((d) => (
                    <button key={d} onClick={() => insertToken(String(d))} className="rounded border px-2 py-1 font-mono text-xs hover:bg-muted">{d}</button>
                  ))}
                </div>
                <p className="mb-1 mt-3 text-xs font-semibold">常数</p>
                <div className="flex flex-wrap gap-1.5">
                  {catalog?.constants.map((c, i) => (
                    <button key={i} onClick={() => insertToken(String(c))} className="rounded border px-2 py-1 font-mono text-xs hover:bg-muted">{c}</button>
                  ))}
                </div>
              </TabsContent>

              <TabsContent value="presets" className="mt-3">
                <div className="space-y-1.5">
                  {catalog?.expression_presets.map((p) => (
                    <button key={p.name} onClick={() => { setExpr(p.expr); setParseState(null); setResult(null) }} className="flex w-full flex-col gap-1 rounded-md border p-2.5 text-left hover:bg-muted/60">
                      <span className="text-xs font-semibold">{p.name}</span>
                      <code className="truncate font-mono text-[10px] text-muted-foreground">{p.expr}</code>
                    </button>
                  ))}
                </div>
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>
      </div>

      {/* 右：编辑器 + 结果 */}
      <div className="space-y-4 lg:col-span-8">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle className="text-base">表达式编辑器</CardTitle>
              <CardDescription>AlphaGen 用前缀函数式语法：Op(arg1, arg2)</CardDescription>
            </div>
            <Badge variant="outline"><Braces className="mr-1 h-3 w-3" />前缀语法</Badge>
          </CardHeader>
          <CardContent className="space-y-3">
            <Textarea
              ref={textareaRef}
              value={expr}
              onChange={(e) => { setExpr(e.target.value); setParseState(null) }}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); evaluate() }
              }}
              className="min-h-[90px] text-sm"
              placeholder="例如：Sub(Div(Ref($close,20),$close),1)"
              aria-label="Alpha 表达式"
            />
            <div className="flex flex-wrap items-center gap-3 rounded-lg border bg-muted/20 p-2.5">
              {(catalog?.evaluate_params || []).map((p) => (
                <div key={p.key} className="flex items-center gap-2" title={p.desc}>
                  <Label className="text-xs whitespace-nowrap">{p.label}</Label>
                  <Input
                    type={p.type === "int" || p.type === "float" ? "number" : "text"}
                    className="h-8 w-28 text-xs"
                    min={p.min}
                    max={p.max}
                    step={p.step}
                    placeholder={p.type === "str" ? "全区间" : undefined}
                    value={evalCfg[p.key] ?? p.default ?? ""}
                    onChange={(e) => setEvalCfg({
                      ...evalCfg,
                      [p.key]: p.type === "int" ? (e.target.value === "" ? "" : parseInt(e.target.value))
                        : p.type === "float" ? (e.target.value === "" ? "" : parseFloat(e.target.value))
                        : e.target.value,
                    })}
                  />
                </div>
              ))}
              <div className="flex items-center gap-2">
                <Label className="text-xs whitespace-nowrap">数据</Label>
                <Select value={dataFile || "__demo"} onValueChange={(v) => setDataFile(v === "__demo" ? "" : v)}>
                  <SelectTrigger className="h-8 w-40 text-xs"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__demo" className="text-xs">示例数据</SelectItem>
                    {dataFiles.map((f) => <SelectItem key={f} value={f} className="text-xs font-mono">{f}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="outline" size="sm" onClick={validate}><Check className="h-3.5 w-3.5" /> 校验语法</Button>
              <Button size="sm" onClick={evaluate} disabled={evaluating}>
                {evaluating ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />} 运行评估
              </Button>
              <button onClick={() => { navigator.clipboard?.writeText(expr); setCopied(true); setTimeout(() => setCopied(false), 1200) }} className="rounded p-1.5 text-muted-foreground hover:bg-muted">
                {copied ? <Check className="h-4 w-4 text-emerald-500" /> : <Copy className="h-4 w-4" />}
              </button>
            </div>
            {parseState && (
              <div className={cn("flex items-start gap-2 rounded-md p-2.5 text-xs", parseState.ok ? "bg-emerald-50 text-emerald-700" : "bg-red-50 text-red-700")}>
                {parseState.ok ? <Check className="mt-0.5 h-3.5 w-3.5 shrink-0" /> : <X className="mt-0.5 h-3.5 w-3.5 shrink-0" />}
                <span className="break-all font-mono">{parseState.msg}</span>
              </div>
            )}
          </CardContent>
        </Card>

        {result && result.ok ? (
          <>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <MetricCard title="IC" value={result.ic} color="#2563eb" icon={TrendingUp} hint="因子与未来收益相关系数" />
              <MetricCard title="Rank IC" value={result.rank_ic} color="#7c3aed" icon={Activity} hint="秩相关，抗异常值" />
              <MetricCard title="ICIR" value={result.icir} color="#0891b2" icon={Sigma} hint="IC 均值/标准差" />
              <MetricCard title="NW t 统计量" value={result.ic_tstat} color="#c2410c" icon={Activity} hint={`Newey-West 自相关修正（${result.ic_periods ?? "—"} 段）`} />
            </div>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" onClick={() => nav("/backtest", { state: { expression: expr } })}>
                <TrendingUp className="mr-1 h-3.5 w-3.5" /> 用此表达式回测
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => nav("/research", { state: { kb: { expression: expr, name: expr.slice(0, 40) } } })}
              >
                <Braces className="mr-1 h-3.5 w-3.5" /> 收藏到知识库
              </Button>
            </div>
            <Card>
              <CardHeader>
                <CardTitle className="text-base">滚动 IC 序列</CardTitle>
                <CardDescription>周期 {evalCfg.ic_period ?? "—"} · 共 {result.n_days} 个交易日 · 因子均值 {result.factor_mean}</CardDescription>
              </CardHeader>
              <CardContent className="pl-2">
                <div className="h-[240px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={series} margin={{ left: 8, right: 8 }}>
                      <defs>
                        <linearGradient id="icGrad" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="#7c3aed" stopOpacity={0.35} />
                          <stop offset="100%" stopColor="#7c3aed" stopOpacity={0} />
                        </linearGradient>
                      </defs>
                      <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#eee" />
                      <XAxis dataKey="i" tick={{ fontSize: 10 }} tickLine={false} axisLine={false} tickFormatter={(v) => `${v + 1}`} />
                      <YAxis tick={{ fontSize: 10 }} tickLine={false} axisLine={false} width={48} />
                      <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8 }} labelFormatter={tradingDayLabel} />
                      <Area type="monotone" dataKey="ic" name="IC" stroke="#7c3aed" strokeWidth={1.5} fill="url(#icGrad)" dot={false} />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="text-base">评估完整输出</CardTitle>
                <CardDescription>包含后端返回的全部字段（IC / RankIC / ICIR / NW t 统计量 / 因子统计 / 滚动序列）</CardDescription>
              </CardHeader>
              <CardContent>
                <JsonBlock value={result} title="展开 JSON" />
              </CardContent>
            </Card>
          </>
        ) : result && !result.ok ? (
          <Card><CardContent className="space-y-2 pt-6">
            <div className="rounded-md bg-red-50 p-3 text-xs text-red-700">{result.error}</div>
            <JsonBlock value={result} title="错误详情 JSON" className="rounded-md bg-muted/30 p-2" />
          </CardContent></Card>
        ) : (
          <Card>
            <CardContent className="flex flex-col items-center justify-center py-16 text-center">
              <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-full bg-muted"><Wand2 className="h-6 w-6 text-muted-foreground" /></div>
              <p className="text-sm font-medium">编写表达式并点击「运行评估」</p>
              <p className="mt-1 text-xs text-muted-foreground">将实时计算 IC、RankIC、ICIR 与滚动 IC 曲线</p>
              <div className="mt-4 flex items-center gap-1.5 rounded-md bg-muted/60 px-3 py-2 text-[10px] text-muted-foreground">
                <Info className="h-3 w-3" /> 提示：除法用 Div(a,b)，减法用 Sub(a,b)，引用用 Ref($close,20)
              </div>
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  )
}

function MetricCard({ title, value, color, icon: Icon, hint }: any) {
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-1.5">
        <CardTitle className="text-xs font-medium text-muted-foreground">{title}</CardTitle>
        <Icon className="h-4 w-4" style={{ color }} />
      </CardHeader>
      <CardContent>
        <div className="text-2xl font-bold" style={{ color }}>{value ?? "—"}</div>
        <p className="mt-1 text-[10px] text-muted-foreground">{hint}</p>
      </CardContent>
    </Card>
  )
}
