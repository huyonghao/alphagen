import * as React from "react"
import {
  Database, FileSpreadsheet, Eye, Sparkles, RefreshCw, ShieldCheck,
  ShieldAlert, AlertTriangle, Check, X, Loader2, ChevronDown, ChevronUp,
  Search, Download, KeyRound,
} from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table"
import { api, type Catalog, type ParamDef } from "@/lib/api"
import { JsonBlock, ParamControl, initParams } from "@/components/ParamControls"
import { toast } from "@/components/Toast"
import { cn } from "@/lib/utils"

/** 数据口径的中文名称：single=单标的时序、cross=横截面面板、both=两者皆可，与校验卡片保持一致。 */
const MODE_LABELS: Record<string, string> = {
  single: "单标的", cross: "横截面", both: "两者皆可", none: "不可用",
}

type ModeReport = {
  usable: boolean
  errors: string[]
  warnings: string[]
  stats: Record<string, any>
}
type ValidateReport = {
  ok: boolean
  usable_modes: string[]
  recommend: string
  rows: number
  columns: string[]
  summary: string
  single: ModeReport
  cross: ModeReport
}

export default function Data() {
  const [items, setItems] = React.useState<any[]>([])
  const [preview, setPreview] = React.useState<any>(null)
  const [previewName, setPreviewName] = React.useState("")
  const [catalog, setCatalog] = React.useState<Catalog | null>(null)
  const [gen, setGen] = React.useState<Record<string, any>>({})
  const [busy, setBusy] = React.useState(false)
  const [validating, setValidating] = React.useState<string>("")
  const [report, setReport] = React.useState<{ name: string; data: ValidateReport } | null>(null)
  const [uploadErr, setUploadErr] = React.useState<string>("")
  const [dragOver, setDragOver] = React.useState(false)
  const [listLoading, setListLoading] = React.useState(true)
  const [listError, setListError] = React.useState("")
  const [previewLoading, setPreviewLoading] = React.useState(false)
  const fileRef = React.useRef<HTMLInputElement>(null)
  const [fuyao, setFuyao] = React.useState<Record<string, any>>({})
  React.useEffect(() => {
    const p: Record<string, any> = {}
    ;(catalog?.fuyao_fetch_params || []).forEach((x: ParamDef) => { p[x.key] = x.default })
    setFuyao(p)
  }, [catalog])

  const load = React.useCallback(() => {
    setListLoading(true)
    setListError("")
    return api.dataList()
      .then((d) => setItems(d.items || []))
      .catch((e) => { setListError(e?.message || "数据列表加载失败"); toast.error("数据列表加载失败", e?.message) })
      .finally(() => setListLoading(false))
  }, [])
  React.useEffect(() => {
    load()
    api.catalog().then((c) => {
      setCatalog(c)
      const p: Record<string, any> = {}
      ;(c.data_gen_params || []).forEach((x: ParamDef) => { p[x.key] = x.default })
      setGen(p)
    }).catch(() => {})
  }, [load])

  async function upload(file: File) {
    setBusy(true); setUploadErr(""); setReport(null)
    try {
      const d = await api.uploadData(file)
      setReport({ name: d.name, data: d.report })
      load()
      toast.success("上传成功", `${d.name} 已保存${d.report?.ok ? "，可用于挖掘" : "，但校验未通过，请查看报告"}`)
    } catch (e: any) {
      setUploadErr(e.message || "上传失败")
      if (e.report) setReport({ name: file.name, data: e.report })
      toast.error("上传失败", e.message || String(e))
    } finally { setBusy(false) }
  }

  async function generate() {
    setBusy(true); setUploadErr("")
    try {
      const d = await api.generateData(gen)
      setReport({ name: d.name, data: d.report })
      load()
      toast.success("示例数据已生成", d.name)
    } catch (e: any) {
      setUploadErr(e.message || "生成失败")
      toast.error("生成失败", e.message || String(e))
    } finally { setBusy(false) }
  }

  async function showPreview(name: string) {
    setPreviewName(name)
    setPreviewLoading(true)
    try {
      const d = await api.dataPreview(name, 40)
      setPreview(d)
    } catch (e: any) {
      toast.error("预览失败", e?.message || String(e))
    } finally {
      setPreviewLoading(false)
    }
  }

  async function validate(name: string) {
    setValidating(name); setUploadErr("")
    try {
      const d = await api.validateData(name, "auto")
      setReport({ name: d.name, data: d.report })
      if (d.report?.ok) {
        const modes = (d.report.usable_modes || []).map((m: string) => MODE_LABELS[m] || m).join(" / ") || "—"
        toast.success("校验通过", `${d.name} 可用于：${modes} 挖掘`)
      }
      else toast.error("校验未通过", `${d.name}：${d.report?.summary || "请查看校验报告"}`)
    } catch (e: any) {
      setUploadErr(e.message || "校验失败")
      toast.error("校验失败", e.message || String(e))
    } finally { setValidating("") }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-12">
      <div className="space-y-4 lg:col-span-5">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">数据文件</CardTitle>
            <CardDescription>支持 CSV / Parquet / Feather · 导入即校验能否挖掘</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="space-y-2">
              {items.map((it) => (
                <div key={it.path} className="flex items-center gap-2 rounded-lg border p-3">
                  <div className="flex h-9 w-9 items-center justify-center rounded-md bg-muted"><FileSpreadsheet className="h-4 w-4 text-muted-foreground" /></div>
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-mono text-xs font-medium">{it.name}</p>
                    <p className="text-[10px] text-muted-foreground">{it.size_kb} KB · {it.source}</p>
                  </div>
                  <Button variant="ghost" size="icon" onClick={() => validate(it.name)} title="校验能否挖掘" aria-label={`校验 ${it.name}`} disabled={validating === it.name}>
                    {validating === it.name ? <Loader2 className="h-4 w-4 animate-spin" /> : <ShieldCheck className="h-4 w-4" />}
                  </Button>
                  <Button variant="ghost" size="icon" onClick={() => showPreview(it.name)} title="预览" aria-label={`预览 ${it.name}`}><Eye className="h-4 w-4" /></Button>
                </div>
              ))}
              {listLoading && items.length === 0 && (
                <p className="flex items-center justify-center gap-2 py-6 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" /> 加载数据列表…
                </p>
              )}
              {listError && (
                <div className="flex items-center justify-between gap-2 rounded-md border border-red-200 bg-red-50 p-2 text-xs text-red-700">
                  <span>{listError}</span>
                  <Button size="sm" variant="outline" onClick={load}>重试</Button>
                </div>
              )}
              {!listLoading && !listError && items.length === 0 && <p className="py-6 text-center text-sm text-muted-foreground">暂无数据文件</p>}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">上传数据</CardTitle>
            <CardDescription>需含 date/open/high/low/close/volume 列；横截面另需 instrument 列</CardDescription>
          </CardHeader>
          <CardContent>
            <input ref={fileRef} type="file" accept=".csv,.parquet,.pq,.feather,.ft,.gz" className="hidden" onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />
            <button
              type="button"
              onClick={() => fileRef.current?.click()}
              onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault()
                setDragOver(false)
                const f = e.dataTransfer?.files?.[0]
                if (f) upload(f)
              }}
              className={cn(
                "flex w-full flex-col items-center gap-2 rounded-lg border-2 border-dashed p-8 text-center transition-colors",
                dragOver ? "border-primary bg-primary/5" : "hover:border-primary/50 hover:bg-muted/30"
              )}
            >
              {busy ? <RefreshCw className="h-6 w-6 animate-spin text-muted-foreground" /> : <Database className="h-6 w-6 text-muted-foreground" />}
              <p className="text-sm font-medium">{busy ? "处理中…" : dragOver ? "松开鼠标上传" : "点击选择文件，或将文件拖拽到此处"}</p>
              <p className="text-xs text-muted-foreground">CSV / Parquet / Feather · 列名大小写自动归一</p>
            </button>
            {uploadErr && (
              <div className="mt-3 flex items-start gap-2 rounded-md bg-red-50 p-2.5 text-xs text-red-700">
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" /><span>{uploadErr}</span>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base flex items-center gap-2"><Sparkles className="h-4 w-4" /> 生成示例数据</CardTitle>
            <CardDescription>用几何布朗运动生成 OHLCV</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid grid-cols-2 gap-2">
              {(catalog?.data_gen_params || []).map((p) => (
                <div key={p.key} className={["drift", "volatility", "volume_mu", "volume_sigma", "start_price", "open_noise", "hl_noise"].includes(p.key) ? "col-span-2" : ""}>
                  <Label className="text-xs">{p.label}</Label>
                  {p.type === "select" ? (
                    <Select value={String(gen[p.key] ?? p.default)} onValueChange={(v) => setGen({ ...gen, [p.key]: v })}>
                      <SelectTrigger className="mt-1 h-8 text-xs"><SelectValue /></SelectTrigger>
                      <SelectContent>{p.options?.map((o) => <SelectItem key={o} value={o} className="text-xs">{o}</SelectItem>)}</SelectContent>
                    </Select>
                  ) : (
                    <Input
                      type={p.type === "int" || p.type === "float" ? "number" : "text"}
                      className="mt-1 h-8 text-xs"
                      value={gen[p.key] ?? p.default}
                      min={p.min} max={p.max} step={p.step}
                      onChange={(e) => setGen({ ...gen, [p.key]: p.type === "int" ? parseInt(e.target.value) || 0 : p.type === "float" ? parseFloat(e.target.value) || 0 : e.target.value })}
                    />
                  )}
                </div>
              ))}
            </div>
            <Button className="w-full" size="sm" onClick={generate} disabled={busy}>
              {busy ? "生成中…" : "生成并保存"}
            </Button>
          </CardContent>
        </Card>

        <FuyaoCard
          params={catalog?.fuyao_fetch_params || []}
          searchParams={catalog?.fuyao_search_params || []}
          values={fuyao}
          onChange={setFuyao}
          onFetched={(d) => { setReport({ name: d.name, data: d.report }); load(); toast.success("行情拉取成功", d.name) }}
        />
      </div>

      <div className="space-y-4 lg:col-span-7">
        {/* 校验报告 */}
        {report && <ValidationCard name={report.name} report={report.data} />}

        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle className="text-base">数据预览</CardTitle>
              <CardDescription>{preview ? `${previewName} · 共 ${preview.total_rows} 行` : "选择文件查看前几行"}</CardDescription>
            </div>
            {preview && (
              <Button variant="ghost" size="icon" onClick={() => showPreview(previewName)} aria-label="刷新预览" title="刷新预览">
                <RefreshCw className={cn("h-4 w-4", previewLoading && "animate-spin")} />
              </Button>
            )}
          </CardHeader>
          <CardContent>
            {previewLoading ? (
              <p className="flex items-center justify-center gap-2 py-16 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" /> 加载预览…
              </p>
            ) : preview ? (
              <div className="overflow-auto rounded-lg border">
                <Table>
                  <TableHeader><TableRow>{preview.columns.map((c: string) => <TableHead key={c} className="whitespace-nowrap">{c}</TableHead>)}</TableRow></TableHeader>
                  <TableBody>
                    {preview.rows.map((r: any, i: number) => (
                      <TableRow key={i}>
                        {preview.columns.map((c: string) => <TableCell key={c} className="whitespace-nowrap font-mono text-[11px]">{typeof r[c] === "number" ? r[c].toFixed(3) : r[c]}</TableCell>)}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ) : (
              <div className="flex flex-col items-center justify-center py-16 text-center">
                <Database className="h-10 w-10 text-muted-foreground" />
                <p className="mt-3 text-sm font-medium">点击上方数据文件的预览按钮</p>
                <p className="mt-1 text-xs text-muted-foreground">表格将在此显示</p>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  )
}

export function FuyaoCard({
  params, searchParams = [], values, onChange, onFetched,
}: {
  params: ParamDef[]
  searchParams?: ParamDef[]
  values: Record<string, any>
  onChange: (v: Record<string, any>) => void
  onFetched: (d: any) => void
}) {
  // 默认值始终跟随 catalog；用户改动存 overrides，避免 props 引用变化触发渲染循环
  const [searchOverrides, setSearchOverrides] = React.useState<Record<string, any>>({})
  const searchCfg = React.useMemo(
    () => ({ ...initParams(searchParams), ...searchOverrides }),
    [searchParams, searchOverrides]
  )
  const [query, setQuery] = React.useState("")
  const [hits, setHits] = React.useState<any[]>([])
  const [searching, setSearching] = React.useState(false)
  const [busy, setBusy] = React.useState(false)
  const [err, setErr] = React.useState("")
  const [result, setResult] = React.useState<any>(null)

  // API Key 状态完全由前端本地维护：不向后端查询（后端从不读环境变量）。
  const apiKey = String(values.api_key ?? "")
  const configured = apiKey.trim().length > 0
  const keyMasked = configured
    ? (apiKey.length <= 6 ? "***" : apiKey.slice(0, 3) + "***" + apiKey.slice(-3))
    : ""

  async function search() {
    if (!query.trim()) return
    if (!configured) { setErr("请先在下方填入 API Key（本次使用，不会保存）"); return }
    setSearching(true); setErr("")
    try {
      const d = await api.fuyaoSearch(query.trim(), apiKey, { ...searchCfg })
      setHits(d.items || [])
    } catch (e: any) {
      setErr(e.message || "检索失败"); setHits([])
    } finally { setSearching(false) }
  }

  async function fetchKlines() {
    if (!configured) { setErr("请先在下方填入 API Key（本次使用，不会保存）"); return }
    setBusy(true); setErr(""); setResult(null)
    try {
      const d = await api.fuyaoFetch(values)
      if (!d.ok) throw new Error(d.error || "拉取失败")
      setResult(d)
      onFetched(d)
    } catch (e: any) {
      setErr(e.message || "拉取失败")
    } finally { setBusy(false) }
  }

  const visibleParams = params.filter((p) => {
    if (!p.showWhen) return true
    return Object.entries(p.showWhen).every(([k, allowed]) => allowed.includes(values[k] ?? p.default))
  })
  const resultModeLabel: Record<string, string> = {
    history: "历史 K 线", snapshot: "行情快照", intraday: "分时",
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base flex items-center gap-2">
          <Download className="h-4 w-4" /> 同花顺 fuyao 获取行情（股票/指数/ETF/期货/期权）
        </CardTitle>
        <CardDescription className="flex items-center gap-1.5">
          <KeyRound className="h-3.5 w-3.5" />
          {configured
            ? <>API Key 已填入（{keyMasked}）· 仅本次使用不保存 · 支持历史K线 / 批量面板 / 快照 / 分时</>
            : <>请在下方填入 API Key（本次使用，不会保存）；后端不读取任何环境变量</>}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {/* 标的检索 */}
        <div className="space-y-1.5">
          <Label className="text-xs">标的检索（名称 / 代码 → thscode，支持交易所与资产类型过滤）</Label>
          <div className="flex gap-1.5">
            <Input
              className="h-8 text-xs"
              placeholder="如：贵州茅台 / 510300 / CU2601"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && search()}
            />
            <Button size="sm" className="h-8" onClick={search} disabled={searching || !query.trim()} aria-label="检索标的">
              {searching ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}
            </Button>
          </div>
          {searchParams.length > 0 && (
            <div className="flex flex-wrap items-end gap-2">
              {searchParams.map((p) => (
                <ParamControl
                  key={p.key}
                  param={p}
                  value={searchCfg[p.key]}
                  onChange={(v) => setSearchOverrides({ ...searchOverrides, [p.key]: v })}
                />
              ))}
            </div>
          )}
          {hits.length > 0 && (
            <div className="max-h-32 overflow-auto rounded-md border">
              {hits.map((h, i) => (
                <button
                  key={i}
                  className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-xs hover:bg-muted"
                  onClick={() => { onChange({ ...values, thscode: h.thscode }); setHits([]) }}
                >
                  <span className="font-medium">{h.name}</span>
                  <span className="font-mono text-muted-foreground">{h.thscode}</span>
                  <span className="ml-auto text-[10px] text-muted-foreground">{h.asset_type}{h.exchange ? ` · ${h.exchange}` : ""}</span>
                </button>
              ))}
            </div>
          )}
        </div>

        {/* 拉取参数（catalog 动态渲染 + showWhen 条件显示） */}
        <div className="grid grid-cols-2 gap-2">
          {visibleParams.map((p) => (
            <div key={p.key} className={["thscode", "api_key", "filename"].includes(p.key) ? "col-span-2" : ""}>
              <Label className="text-xs" title={p.desc}>{p.label}{p.sensitive && " · 本次"}</Label>
              {p.type === "bool" ? (
                <div className="mt-1.5 flex items-center gap-2">
                  <Switch
                    checked={Boolean(values[p.key] ?? p.default)}
                    onCheckedChange={(v) => onChange({ ...values, [p.key]: v })}
                  />
                  <span className="text-[11px] text-muted-foreground">{Boolean(values[p.key] ?? p.default) ? "开启" : "关闭"}</span>
                </div>
              ) : p.type === "select" ? (
                <Select
                  value={String(values[p.key] ?? p.default ?? "")}
                  onValueChange={(v) => onChange({ ...values, [p.key]: v })}
                >
                  <SelectTrigger className="mt-1 h-8 text-xs"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {(p.options || []).map((o) => (
                      <SelectItem key={o} value={o} className="text-xs">{p.option_labels?.[o] || o}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              ) : (
                <Input
                  type={p.sensitive ? "password" : "text"}
                  className="mt-1 h-8 text-xs"
                  placeholder={p.sensitive ? "必填：本次使用的 API Key" : ""}
                  value={values[p.key] ?? p.default}
                  onChange={(e) => onChange({ ...values, [p.key]: e.target.value })}
                />
              )}
              {p.desc && <p className="mt-1 text-[10px] leading-snug text-muted-foreground">{p.desc}</p>}
            </div>
          ))}
        </div>

        <Button className="w-full" size="sm" onClick={fetchKlines} disabled={busy}>
          {busy ? "拉取中…" : "拉取并保存"}
        </Button>
        {err && (
          <div className="flex items-start gap-2 rounded-md bg-red-50 p-2.5 text-xs text-red-700">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" /><span>{err}</span>
          </div>
        )}
        {result && (
          <div className="space-y-2 rounded-md border p-2.5 text-xs">
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant="secondary">{result.name}</Badge>
              <Badge variant="outline">{result.asset_type}</Badge>
              <Badge variant="outline">{resultModeLabel[result.mode] || result.mode}</Badge>
              {result.batch && <Badge variant="outline">批量面板</Badge>}
              <span className="text-muted-foreground">行数 {result.rows}</span>
              <span className="text-muted-foreground">周期 {result.interval}</span>
              {result.mode === "history" && (
                <span className="text-muted-foreground">
                  区间 {result.start || "最近100根"} ~ {result.end || (result.start ? "今天" : "最近100根")}
                </span>
              )}
              {result.mode === "history" && result.asset_type === "a-share" && (
                <span className="text-muted-foreground">复权 {result.adjust}</span>
              )}
              {result.mode === "intraday" && (
                <span className="text-muted-foreground">阶段 {result.session} · 交易日 {result.trade_date}</span>
              )}
              {result.thscodes && result.thscodes.length > 1 && (
                <span className="text-muted-foreground">代码 {result.thscodes.join(", ")}</span>
              )}
            </div>
            <JsonBlock value={result} title="fuyao 行情完整输出 JSON" />
          </div>
        )}
      </CardContent>
    </Card>
  )
}

export function ModeBlock({ title, rep, bad }: { title: string; rep: ModeReport | undefined; bad: boolean }) {
  const [open, setOpen] = React.useState(false)
  if (!rep) return null
  const hasIssues = rep.errors.length > 0 || rep.warnings.length > 0
  return (
    <div className={cn("rounded-lg border", rep.usable ? "border-emerald-200 bg-emerald-50/50" : "border-red-200 bg-red-50/50")}>
      <button onClick={() => setOpen((o) => !o)} className="flex w-full items-center gap-2 p-2.5 text-left">
        {rep.usable ? <Check className="h-4 w-4 text-emerald-600" /> : <X className="h-4 w-4 text-red-600" />}
        <span className="text-xs font-semibold">{title}</span>
        <Badge variant={rep.usable ? "success" : "destructive"} className="text-[10px]">{rep.usable ? "可用" : "不可用"}</Badge>
        {hasIssues && <span className="text-[10px] text-muted-foreground">{rep.errors.length} 错误 / {rep.warnings.length} 警告</span>}
        <span className="ml-auto">{open ? <ChevronUp className="h-3.5 w-3.5 text-muted-foreground" /> : <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />}</span>
      </button>
      {open && (
        <div className="space-y-1.5 border-t px-3 py-2.5 text-xs">
          {rep.errors.map((e, i) => (
            <div key={"e" + i} className="flex items-start gap-1.5 text-red-700"><X className="mt-0.5 h-3.5 w-3.5 shrink-0" /><span className="break-all">{e}</span></div>
          ))}
          {rep.warnings.map((w, i) => (
            <div key={"w" + i} className="flex items-start gap-1.5 text-amber-700"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /><span className="break-all">{w}</span></div>
          ))}
          {!hasIssues && <p className="text-emerald-700">数据符合挖掘要求，无问题。</p>}
          {rep.stats && Object.keys(rep.stats).length > 0 && (
            <div className="mt-2 flex flex-wrap gap-1.5 border-t pt-2">
              {Object.entries(rep.stats).map(([k, v]) => (
                <span key={k} className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">{k}={String(v)}</span>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export function ValidationCard({ name, report }: { name: string; report: ValidateReport }) {
  if (!report) return null
  const ok = !!report.ok
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between">
        <div className="flex items-center gap-2">
          {ok ? <ShieldCheck className="h-5 w-5 text-emerald-600" /> : <ShieldAlert className="h-5 w-5 text-red-600" />}
          <div>
            <CardTitle className="text-base">导入校验报告</CardTitle>
            <CardDescription className="font-mono">{name} · {report.rows} 行 · {report.columns?.length || 0} 列</CardDescription>
          </div>
        </div>
        <Badge variant={ok ? "success" : "destructive"}>
          {ok ? `推荐：${MODE_LABELS[report.recommend] || report.recommend}` : "不可挖掘"}
        </Badge>
      </CardHeader>
      <CardContent className="space-y-2.5">
        <div className={cn("rounded-md p-2.5 text-xs", ok ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-800")}>
          {report.summary}
        </div>
        <ModeBlock title="单标的口径（时序 IC）" rep={report.single} bad={false} />
        <ModeBlock title="横截面口径（long 面板 IC）" rep={report.cross} bad={false} />
        <JsonBlock value={report} title="校验报告完整输出 JSON" className="rounded-md bg-muted/30 p-2" />
      </CardContent>
    </Card>
  )
}
