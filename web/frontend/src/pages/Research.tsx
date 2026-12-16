import * as React from "react"
import { useLocation, useNavigate } from "react-router-dom"
import { ShieldCheck, Database, BookOpen, Cpu, ListChecks, RefreshCw, Play, Trash2, Download, Save, Search, FileText } from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Badge } from "@/components/ui/badge"
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs"
import { api, type Catalog, type ParamDef } from "@/lib/api"
import { initParams, ParamControl, ParamsGrid, JsonBlock } from "@/components/ParamControls"
import { ConfirmDialog } from "@/components/ConfirmDialog"
import { toast } from "@/components/Toast"
import { usePersistentState } from "@/lib/usePersistentState"

function sampleReturns(): number[][] {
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

export default function Research() {
  const location = useLocation()
  const nav = useNavigate()
  const [catalog, setCatalog] = React.useState<Catalog | null>(null)
  const [tab, setTab] = usePersistentState<string>("research.tab", "robust")
  const [error, setError] = React.useState("")
  // 二次确认：记录待执行的破坏性操作
  const [confirm, setConfirm] = React.useState<null | {
    title: string; description: string; confirmLabel: string; onConfirm: () => Promise<void>
  }>(null)

  // 稳健性
  const [returnsText, setReturnsText] = React.useState("")
  const [robustCfg, setRobustCfg] = React.useState<Record<string, any>>({})
  const [robust, setRobust] = React.useState<any>(null)

  // 市场与撮合
  const [markets, setMarkets] = React.useState<any[]>([])
  const [marketCode, setMarketCode] = React.useState("CN")
  const [marketCfg, setMarketCfg] = React.useState<Record<string, any>>({})
  const [marketOverrides, setMarketOverrides] = React.useState<Record<string, any>>({})
  const [validateCfg, setValidateCfg] = React.useState<Record<string, any>>({})
  const [validateReport, setValidateReport] = React.useState<any>(null)
  const [execCfg, setExecCfg] = React.useState<Record<string, any>>({})
  const [orderCfg, setOrderCfg] = React.useState<Record<string, any>>({})
  const [simResult, setSimResult] = React.useState<any>(null)
  const [calibCfg, setCalibCfg] = React.useState<Record<string, any>>({})
  const [tradesText, setTradesText] = React.useState(JSON.stringify([
    { participation: 0.02, slippage_bps: 2.4 },
    { participation: 0.05, slippage_bps: 3.9 },
    { participation: 0.1, slippage_bps: 5.8 },
    { participation: 0.2, slippage_bps: 8.1 },
  ], null, 2))
  const [calibResult, setCalibResult] = React.useState<any>(null)

  // 知识库
  const [kbItems, setKbItems] = React.useState<any[]>([])
  const [kbStats, setKbStats] = React.useState<any>(null)
  const [kbQuery, setKbQuery] = React.useState("")
  const [kbCategory, setKbCategory] = React.useState("")
  const [kbTag, setKbTag] = React.useState("")
  const [kbCfg, setKbCfg] = React.useState<Record<string, any>>({})
  const [kbForm, setKbForm] = React.useState({
    name: "", expression: "", category: "momentum", tags: "", description: "", source: "manual", metrics: "{}",
  })
  const [editingId, setEditingId] = React.useState<string | null>(null)
  const [poolPath, setPoolPath] = React.useState("")
  const [exportMd, setExportMd] = React.useState("")

  // 数据治理
  const [govFile, setGovFile] = React.useState("")
  const [govCfg, setGovCfg] = React.useState<Record<string, any>>({})
  const [actionsText, setActionsText] = React.useState(JSON.stringify([
    { date: "2020-06-01", action_type: "split", ratio: 2.0 },
  ], null, 2))
  const [universeText, setUniverseText] = React.useState(JSON.stringify([
    { symbol: "A", list_date: "2020-01-01", delist_date: null },
    { symbol: "B", list_date: "2020-01-01", delist_date: "2020-08-01" },
  ], null, 2))
  const [govResult, setGovResult] = React.useState<any>(null)
  const [pitResult, setPitResult] = React.useState<any>(null)

  // 实验注册表
  const [expCfg, setExpCfg] = React.useState<Record<string, any>>({})
  const [expData, setExpData] = React.useState<any>(null)
  const [expDetail, setExpDetail] = React.useState<any>(null)

  // 队列
  const [queueCfg, setQueueCfg] = React.useState<Record<string, any>>({})
  const [queue, setQueue] = React.useState<any>(null)
  const [jobDetail, setJobDetail] = React.useState<any>(null)

  // 支持从表达式实验室收藏表达式：切到知识库并预填表单
  React.useEffect(() => {
    const st = location.state as { kb?: { name?: string; expression?: string } } | null
    if (st?.kb) {
      setTab("kb")
      setKbForm((f) => ({
        ...f,
        name: st.kb?.name ?? f.name,
        expression: st.kb?.expression ?? f.expression,
      }))
      nav(location.pathname, { replace: true, state: null })
    }
  }, [location.state, location.pathname, nav, setTab])

  const loadKnowledge = React.useCallback(async () => {
    const limit = kbCfg.limit ?? 200
    const d = await api.knowledgeList({
      query: kbQuery || undefined,
      category: kbCategory || undefined,
      tag: kbTag || undefined,
      limit,
    })
    setKbItems(d.items || [])
    setKbStats(d.stats || null)
  }, [kbQuery, kbCategory, kbTag, kbCfg.limit])

  const loadQueue = React.useCallback(async () => {
    const d = await api.queueStatus(queueCfg.limit ?? 50)
    setQueue(d)
    if (jobDetail?.id) {
      try {
        const j = await api.queueJob(jobDetail.id)
        setJobDetail(j.job)
      } catch {
        /* 任务可能已被清理 */
      }
    }
  }, [queueCfg.limit, jobDetail?.id])

  React.useEffect(() => {
    api.catalog().then((c) => {
      setCatalog(c)
      setRobustCfg(initParams(c.robustness_params))
      setExecCfg(initParams(c.execution_params))
      setOrderCfg(initParams(c.order_params))
      setCalibCfg(initParams(c.calibration_params))
      setValidateCfg(initParams(c.market_validate_params))
      setGovCfg(initParams(c.governance_params))
      setKbCfg(initParams(c.knowledge_params))
      setQueueCfg(initParams(c.queue_params))
      setExpCfg(initParams(c.experiment_params))
      const defaultSource = ((c.knowledge_params || []) as ParamDef[]).find((p: ParamDef) => p.key === "source")?.default
      const firstCategory = c.knowledge_categories?.[0]?.key
      setKbForm((f) => ({
        ...f,
        source: defaultSource ? String(defaultSource) : f.source,
        category: firstCategory && !c.knowledge_categories.some((x: { key: string }) => x.key === f.category)
          ? firstCategory
          : f.category,
      }))
    }).catch(() => {})
    api.markets().then((d) => {
      setMarkets(d.items || [])
      setMarketOverrides(d.overrides || {})
    }).catch(() => {})
    loadKnowledge().catch(() => {})
    loadQueue().catch(() => {})
    api.experimentsList().then(setExpData).catch(() => {})
    // 仅在挂载时初始化一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const marketFields = (catalog?.market_rule_fields || []) as ParamDef[]
  const marketItem = markets.find((m) => m.code === marketCode)

  React.useEffect(() => {
    if (!marketItem || marketFields.length === 0) return
    const cfg: Record<string, any> = {}
    marketFields.forEach((f) => {
      const v = marketItem[f.key]
      if (f.key === "holidays") cfg[f.key] = (v || []).join(", ")
      else cfg[f.key] = v ?? (f.nullable ? "" : f.default)
    })
    setMarketCfg(cfg)
  }, [marketItem?.code, markets.length, catalog])

  const run = async (fn: () => Promise<void>, successMsg?: string) => {
    setError("")
    try {
      await fn()
      if (successMsg) toast.success(successMsg)
    } catch (e: any) {
      const msg = e.message || String(e)
      setError(msg)
      toast.error("操作失败", msg)
    }
  }

  const robustPayload = () => {
    const cfg = robustCfg
    return {
      returns: JSON.parse(returnsText),
      n_trials: Number(cfg.n_trials ?? 1),
      n_splits: Number(cfg.n_splits ?? 8),
      annualization: Number(cfg.annualization ?? 252),
      max_combinations: Number(cfg.max_combinations ?? 2000),
    }
  }

  const buildOrder = () => {
    const o: any = {
      date: orderCfg.date || "",
      symbol: orderCfg.symbol || "ASSET",
      side: orderCfg.side || "buy",
      order_type: orderCfg.order_type || "market",
      quantity: Number(orderCfg.quantity ?? 100),
    }
    if (orderCfg.limit_price !== "" && orderCfg.limit_price != null) o.limit_price = Number(orderCfg.limit_price)
    if (orderCfg.prev_close !== "" && orderCfg.prev_close != null) o.prev_close = Number(orderCfg.prev_close)
    return o
  }

  const searchKnowledge = () => run(async () => {
    const d = await api.knowledgeSearch({ query: kbQuery, category: kbCategory || undefined, tag: kbTag || undefined, limit: kbCfg.limit })
    setKbItems(d.items || [])
  }, "搜索完成")

  const submitKnowledge = async () => {
    if (!kbForm.name.trim() || !kbForm.expression.trim()) {
      setError("请填写因子名称与表达式")
      toast.error("请填写因子名称与表达式")
      return
    }
    const payload: any = {
      name: kbForm.name,
      expression: kbForm.expression,
      category: kbForm.category,
      tags: kbForm.tags,
      description: kbForm.description,
      source: kbForm.source,
      metrics: JSON.parse(kbForm.metrics || "{}"),
    }
    const wasEditing = Boolean(editingId)
    if (editingId) {
      await api.knowledgeUpdate(editingId, payload)
      setEditingId(null)
    } else {
      await api.knowledgeAdd(payload)
    }
    setKbForm({ name: "", expression: "", category: kbForm.category, tags: "", description: "", source: kbForm.source, metrics: "{}" })
    await loadKnowledge()
    toast.success(wasEditing ? "条目已更新" : "已加入知识库", payload.name)
  }

  return (
    <div className="space-y-4">
      {error && (
        <div className="flex items-start justify-between gap-2 rounded-md border border-red-300 bg-red-50 p-2 text-xs text-red-700">
          <span>{error}</span>
          <button onClick={() => setError("")} className="shrink-0 rounded px-1 hover:bg-red-100" aria-label="关闭错误提示">×</button>
        </div>
      )}
      <ConfirmDialog
        open={Boolean(confirm)}
        title={confirm?.title || ""}
        description={confirm?.description}
        confirmLabel={confirm?.confirmLabel}
        destructive
        onCancel={() => setConfirm(null)}
        onConfirm={async () => {
          if (!confirm) return
          try { await confirm.onConfirm() } catch (e: any) {
            const msg = e.message || String(e)
            setError(msg)
            toast.error("操作失败", msg)
          }
        }}
      />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="flex-wrap">
          <TabsTrigger value="robust"><ShieldCheck className="mr-1 h-4 w-4" />稳健性检验</TabsTrigger>
          <TabsTrigger value="exec"><Cpu className="mr-1 h-4 w-4" />市场与撮合</TabsTrigger>
          <TabsTrigger value="kb"><BookOpen className="mr-1 h-4 w-4" />因子知识库</TabsTrigger>
          <TabsTrigger value="gov"><Database className="mr-1 h-4 w-4" />数据治理</TabsTrigger>
          <TabsTrigger value="queue"><ListChecks className="mr-1 h-4 w-4" />异步队列</TabsTrigger>
          <TabsTrigger value="exp"><FileText className="mr-1 h-4 w-4" />实验追踪</TabsTrigger>
        </TabsList>

        <TabsContent value="robust">
          <div className="grid gap-4 lg:grid-cols-12">
            <Card className="lg:col-span-6">
              <CardHeader>
                <CardTitle className="text-base">PBO / Deflated Sharpe Ratio</CardTitle>
                <CardDescription>
                  输入一维收益序列或 [T, N] 多策略收益矩阵（JSON）。PBO 通过 CSCV 估计回测过拟合概率；DSR 对多重检验做 Sharpe 收缩。
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <Textarea
                  className="min-h-[160px] font-mono text-[11px]"
                  placeholder="例如 [[0.001, -0.002, ...], ...]"
                  value={returnsText}
                  onChange={(e) => setReturnsText(e.target.value)}
                />
                <ParamsGrid params={catalog?.robustness_params} values={robustCfg} onChange={setRobustCfg} />
                <div className="flex flex-wrap items-end gap-3">
                  <Button size="sm" onClick={() => setReturnsText(JSON.stringify(sampleReturns()))}>填入示例收益</Button>
                  <Button size="sm" disabled={!returnsText.trim()} onClick={() => run(async () => {
                    const d = await api.robustnessAnalyze(robustPayload())
                    setRobust(d.result)
                  }, "稳健性检验完成")}><Play className="mr-1 h-4 w-4" />运行检验</Button>
                </div>
              </CardContent>
            </Card>
            <Card className="lg:col-span-6">
              <CardHeader><CardTitle className="text-base">检验结果</CardTitle></CardHeader>
              <CardContent>
                {!robust ? <p className="text-xs text-muted-foreground">尚未运行检验。</p> : (
                  <div className="space-y-3 text-xs">
                    <div className="grid grid-cols-2 gap-3">
                      <div className="rounded-md border p-3">
                        <div className="text-muted-foreground">PBO（过拟合概率）</div>
                        <div className="mt-1 text-xl font-bold">{robust.pbo?.pbo ?? "—"}</div>
                      </div>
                      <div className="rounded-md border p-3">
                        <div className="text-muted-foreground">DSR（校正后显著性）</div>
                        <div className="mt-1 text-xl font-bold">{robust.dsr?.deflated_sharpe ?? "—"}</div>
                        <Badge className="mt-1" variant={robust.dsr?.significant ? "default" : "secondary"}>
                          {robust.dsr?.significant ? "显著" : "不显著"}
                        </Badge>
                      </div>
                    </div>
                    <div className="rounded-md bg-muted/40 p-3 font-mono text-[11px]">
                      候选序列={robust.n_series}·最优序列={robust.best_series_index ?? "—"}
                    </div>
                    {robust.pbo && (
                      <div className="rounded-md bg-muted/40 p-3 font-mono text-[11px]">
                        分块={robust.pbo.n_splits}·组合={robust.pbo.n_combinations}·退化斜率={robust.pbo.degradation_slope}·均值 IS/OOS Sharpe={robust.pbo.mean_is_sharpe}/{robust.pbo.mean_oos_sharpe}
                      </div>
                    )}
                    <div className="rounded-md bg-muted/40 p-3 font-mono text-[11px]">
                      年化 Sharpe={robust.dsr?.sharpe}·期望最大 Sharpe={robust.dsr?.expected_max_sharpe}·haircut={robust.dsr?.haircut}·偏度={robust.dsr?.skew}·峰度={robust.dsr?.kurtosis}
                    </div>
                    <JsonBlock value={robust} />
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="exec">
          <div className="grid gap-4 lg:grid-cols-12">
            <Card className="lg:col-span-12">
              <CardHeader>
                <CardTitle className="text-base">多市场规则</CardTitle>
                <CardDescription>交易单位、涨跌停、费用与结算制度决定撮合结果；可对已上传数据做市场规则校验</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="overflow-auto">
                  <Table>
                    <TableHeader><TableRow>
                      <TableHead>市场</TableHead><TableHead>币种</TableHead><TableHead>时区</TableHead>
                      <TableHead>交易时段</TableHead><TableHead>结算</TableHead><TableHead>最小单位</TableHead>
                      <TableHead>涨跌停</TableHead><TableHead>做空</TableHead><TableHead>佣金率</TableHead>
                      <TableHead>最低佣金</TableHead><TableHead>印花税</TableHead><TableHead>过户费</TableHead>
                      <TableHead>节假日</TableHead>
                    </TableRow></TableHeader>
                    <TableBody>
                      {markets.map((m) => (
                        <TableRow key={m.code}>
                          <TableCell className="text-xs font-medium">{m.name} ({m.code})</TableCell>
                          <TableCell className="text-xs">{m.currency}</TableCell>
                          <TableCell className="text-xs">{m.timezone}</TableCell>
                          <TableCell className="text-xs">{m.session}</TableCell>
                          <TableCell className="text-xs">{m.settlement}</TableCell>
                          <TableCell className="text-xs">{m.lot_size}</TableCell>
                          <TableCell className="text-xs">{m.price_limit_pct != null ? `${(m.price_limit_pct * 100).toFixed(0)}%` : "无"}</TableCell>
                          <TableCell className="text-xs">{m.short_sell ? "支持" : "不支持"}</TableCell>
                          <TableCell className="text-xs">{m.commission_rate}</TableCell>
                          <TableCell className="text-xs">{m.min_commission}</TableCell>
                          <TableCell className="text-xs">{m.stamp_duty_rate}</TableCell>
                          <TableCell className="text-xs">{m.transfer_fee_rate}</TableCell>
                          <TableCell className="text-xs">{(m.holidays || []).join(", ") || "—"}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
                <div className="space-y-2 rounded-md border p-3">
                  <div className="flex flex-wrap items-end gap-3">
                    <div>
                      <Label className="text-[11px]">维护规则的市场</Label>
                      <select
                        className="mt-1 block h-8 rounded-md border bg-background px-2 text-xs"
                        value={marketCode}
                        onChange={(e) => setMarketCode(e.target.value)}
                      >
                        {(catalog?.markets || markets).map((m: any) => (
                          <option key={m.code} value={m.code}>{m.code} · {m.name}</option>
                        ))}
                      </select>
                    </div>
                    <ParamsGrid
                      params={marketFields.map((f) => ({
                        ...f,
                        label: f.label + (marketOverrides?.[marketCode] && Object.prototype.hasOwnProperty.call(marketOverrides[marketCode], f.key) ? "（已覆盖）" : ""),
                      }))}
                      values={marketCfg}
                      onChange={setMarketCfg}
                    />
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button size="sm" onClick={() => run(async () => {
                      const changes: Record<string, any> = {}
                      marketFields.forEach((f) => {
                        const v = marketCfg[f.key]
                        changes[f.key] = f.nullable && v === "" ? null : v
                      })
                      const d = await api.marketsUpdate({ code: marketCode, changes: Object.fromEntries(
                        Object.entries(changes).filter(([k]) => JSON.stringify(changes[k]) !== JSON.stringify(
                          marketItem?.[k] === undefined ? null : (k === "holidays" ? (marketItem?.holidays || []).join(", ") : marketItem?.[k])
                        ))
                      ) })
                      setMarkets(d.items || [])
                      const fresh = await api.markets()
                      setMarkets(fresh.items || [])
                      setMarketOverrides(fresh.overrides || {})
                    }, "市场规则已保存")}><Save className="mr-1 h-4 w-4" />保存市场规则</Button>
                    <Button size="sm" variant="outline" onClick={() => setConfirm({
                      title: "重置市场规则",
                      description: `将清除 ${marketCode} 的自定义覆盖并恢复内置规则，确定继续？`,
                      confirmLabel: "确认重置",
                      onConfirm: async () => {
                        await api.marketsReset({ code: marketCode })
                        const fresh = await api.markets()
                        setMarkets(fresh.items || [])
                        setMarketOverrides(fresh.overrides || {})
                        setConfirm(null)
                      },
                    })}><RefreshCw className="mr-1 h-4 w-4" />重置该市场</Button>
                    <Button size="sm" variant="outline" onClick={() => setConfirm({
                      title: "重置全部市场规则",
                      description: "将清除所有市场的自定义覆盖并恢复内置规则，确定继续？",
                      confirmLabel: "确认重置全部",
                      onConfirm: async () => {
                        await api.marketsReset({})
                        const fresh = await api.markets()
                        setMarkets(fresh.items || [])
                        setMarketOverrides(fresh.overrides || {})
                        setConfirm(null)
                      },
                    })}>重置全部</Button>
                  </div>
                </div>
                <div className="flex flex-wrap items-end gap-3">
                  <ParamsGrid params={catalog?.market_validate_params} values={validateCfg} onChange={setValidateCfg} />
                  <Button size="sm" onClick={() => run(async () => {
                    const d = await api.marketsValidate({ ...validateCfg, market: String(validateCfg.market || "CN") } as any)
                    setValidateReport(d.report)
                  }, "市场规则校验完成")}><Play className="mr-1 h-4 w-4" />校验市场规则</Button>
                </div>
                {validateReport && <JsonBlock value={validateReport} title="市场校验报告" />}
              </CardContent>
            </Card>

            <Card className="lg:col-span-7">
              <CardHeader>
                <CardTitle className="text-base">撮合模拟</CardTitle>
                <CardDescription>市价/限价、部分成交、滑点、平方根冲击、佣金与印花税（默认用示例或已上传数据）</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <ParamsGrid params={catalog?.execution_params} values={execCfg} onChange={setExecCfg} />
                <ParamsGrid params={catalog?.order_params} values={orderCfg} onChange={setOrderCfg} />
                <Button size="sm" onClick={() => run(async () => {
                  const payload: any = { orders: orderCfg.date ? [buildOrder()] : [], config: execCfg }
                  if (calibResult) payload.impact_params = calibResult
                  const d = await api.executionSimulate(payload)
                  setSimResult(d.result)
                }, "撮合模拟完成")}><Play className="mr-1 h-4 w-4" />模拟撮合</Button>
                {simResult && (
                  <div className="space-y-2 rounded-md border p-3 text-[11px]">
                    <div className="flex flex-wrap gap-3">
                      <span>市场 {simResult.market}（{simResult.currency}，{simResult.settlement}）</span>
                      <span>成交 {simResult.summary.n_fills}/{simResult.summary.n_orders}</span>
                      <span>未成交 {simResult.summary.n_unfilled}</span>
                      <span>成交量 {simResult.summary.filled_quantity}</span>
                      <span>成交额 {simResult.summary.notional}</span>
                      <span>费用 {simResult.summary.total_fees}</span>
                      <span>冲击成本 {simResult.summary.impact_cost}</span>
                      <span>滑点成本 {simResult.summary.slippage_cost}</span>
                      <span>总成本 {simResult.summary.total_cost}</span>
                      <span>成交率 {(simResult.summary.fill_ratio * 100).toFixed(1)}%</span>
                    </div>
                    <div className="overflow-auto">
                      <Table>
                        <TableHeader><TableRow>
                          <TableHead>日期</TableHead><TableHead>标的</TableHead><TableHead>方向</TableHead>
                          <TableHead>数量</TableHead><TableHead>成交价</TableHead><TableHead>参考价</TableHead>
                          <TableHead>参与率</TableHead><TableHead>冲击bps</TableHead><TableHead>成交额</TableHead>
                          <TableHead>佣金</TableHead><TableHead>印花税</TableHead><TableHead>过户费</TableHead>
                          <TableHead>总费用</TableHead><TableHead>冲击成本</TableHead><TableHead>滑点成本</TableHead>
                        </TableRow></TableHeader>
                        <TableBody>{simResult.fills.map((f: any, i: number) => (
                          <TableRow key={i}>
                            <TableCell>{f.date}</TableCell><TableCell>{f.symbol}</TableCell><TableCell>{f.side}</TableCell>
                            <TableCell>{f.quantity}</TableCell><TableCell>{f.price}</TableCell><TableCell>{f.reference_price}</TableCell>
                            <TableCell>{f.participation}</TableCell><TableCell>{f.impact_bps}</TableCell><TableCell>{f.notional}</TableCell>
                            <TableCell>{f.fees?.commission}</TableCell><TableCell>{f.fees?.stamp_duty}</TableCell><TableCell>{f.fees?.transfer_fee}</TableCell>
                            <TableCell>{f.fees?.total_fee}</TableCell><TableCell>{f.impact_cost}</TableCell><TableCell>{f.slippage_cost}</TableCell>
                          </TableRow>
                        ))}</TableBody>
                      </Table>
                    </div>
                    {(simResult.unfilled || []).length > 0 && (
                      <div className="space-y-1">
                        <div className="text-muted-foreground">未成交委托：</div>
                        <pre className="overflow-auto rounded bg-muted/40 p-2 font-mono text-[11px]">{JSON.stringify(simResult.unfilled, null, 2)}</pre>
                      </div>
                    )}
                    <JsonBlock value={simResult} title="撮合完整输出 JSON" />
                  </div>
                )}
              </CardContent>
            </Card>

            <Card className="lg:col-span-5">
              <CardHeader>
                <CardTitle className="text-base">市场冲击模型标定</CardTitle>
                <CardDescription>输入成交明细 JSON，最小二乘拟合平方根冲击模型</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                <ParamsGrid params={catalog?.calibration_params} values={calibCfg} onChange={setCalibCfg} />
                <Textarea className="min-h-[120px] font-mono text-[11px]" value={tradesText} onChange={(e) => setTradesText(e.target.value)} />
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" onClick={() => run(async () => {
                    const d = await api.executionCalibrate({ trades: JSON.parse(tradesText), ...calibCfg })
                    setCalibResult(d.result)
                  }, "冲击参数标定完成")}><Play className="mr-1 h-4 w-4" />标定模型</Button>
                  <Button size="sm" variant="outline" disabled={!calibResult} onClick={() => {
                    setExecCfg({
                      ...execCfg,
                      impact_eta: calibResult.eta,
                      impact_gamma: calibResult.gamma,
                      impact_alpha: calibResult.alpha,
                    })
                    toast.success("已回填冲击参数到撮合配置")
                  }}><Save className="mr-1 h-4 w-4" />回填到撮合配置</Button>
                </div>
                {calibResult && (
                  <div className="space-y-2">
                    <div className="rounded-md bg-muted/40 p-3 font-mono text-[11px]">
                      eta={calibResult.eta} gamma={calibResult.gamma} alpha={calibResult.alpha} R²={calibResult.r2} n={calibResult.n_obs}<br />
                      参与率范围={JSON.stringify(calibResult.participation_range)} 平均滑点bps={calibResult.mean_slippage_bps}
                    </div>
                    <JsonBlock value={calibResult} title="标定完整输出 JSON" />
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="kb">
          <div className="grid gap-4 lg:grid-cols-12">
            <Card className="lg:col-span-5">
              <CardHeader>
                <CardTitle className="text-base">新增因子条目</CardTitle>
                <CardDescription>沉淀表达式、分类、标签、来源与实测指标（共 {kbStats?.total ?? 0} 条）</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2">
                <Input className="h-8 text-xs" placeholder="因子名称" value={kbForm.name} onChange={(e) => setKbForm({ ...kbForm, name: e.target.value })} />
                <Textarea className="min-h-[60px] font-mono text-xs" placeholder="表达式，如 Sub(Div(Ref($close,20),$close),1)" value={kbForm.expression} onChange={(e) => setKbForm({ ...kbForm, expression: e.target.value })} />
                <div className="flex gap-2">
                  <select className="h-8 flex-1 rounded-md border bg-background px-2 text-xs" value={kbForm.category} onChange={(e) => setKbForm({ ...kbForm, category: e.target.value })}>
                    {(catalog?.knowledge_categories || []).map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
                  </select>
                  <Input className="h-8 flex-1 text-xs" placeholder="标签,逗号分隔" value={kbForm.tags} onChange={(e) => setKbForm({ ...kbForm, tags: e.target.value })} />
                </div>
                <div className="flex gap-2">
                  <div className="flex-1">
                    <Label className="text-[11px]">来源</Label>
                    <select className="mt-1 block h-8 w-full rounded-md border bg-background px-2 text-xs" value={kbForm.source} onChange={(e) => setKbForm({ ...kbForm, source: e.target.value })}>
                      {((catalog?.knowledge_params || []).find((p) => p.key === "source")?.options || ["manual"]).map((o) => (
                        <option key={o} value={o}>{o}</option>
                      ))}
                    </select>
                  </div>
                  <div className="flex-1">
                    <Label className="text-[11px]">指标（JSON）</Label>
                    <Input className="mt-1 h-8 text-xs" value={kbForm.metrics} onChange={(e) => setKbForm({ ...kbForm, metrics: e.target.value })} />
                  </div>
                </div>
                <Input className="h-8 text-xs" placeholder="说明（可选）" value={kbForm.description} onChange={(e) => setKbForm({ ...kbForm, description: e.target.value })} />
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" disabled={!kbForm.name.trim() || !kbForm.expression.trim()} onClick={() => run(submitKnowledge)}>{editingId ? "更新条目" : "加入知识库"}</Button>
                  {editingId && (
                    <Button size="sm" variant="outline" onClick={() => {
                      setEditingId(null)
                      setKbForm({ name: "", expression: "", category: kbForm.category, tags: "", description: "", source: kbForm.source, metrics: "{}" })
                    }}>取消编辑</Button>
                  )}
                  <Input className="h-8 w-44 text-xs" placeholder="因子池文件名（out 目录）" value={poolPath} onChange={(e) => setPoolPath(e.target.value)} />
                  <Button size="sm" variant="outline" onClick={() => run(async () => {
                    await api.knowledgeImportPool({ path: poolPath })
                    await loadKnowledge()
                  }, "已从因子池导入")}>从因子池导入</Button>
                </div>
              </CardContent>
            </Card>
            <Card className="lg:col-span-7">
              <CardHeader className="flex flex-row items-center justify-between">
                <CardTitle className="text-base">因子列表</CardTitle>
                <div className="flex flex-wrap items-center gap-2">
                  <Input
                    className="h-8 w-36 text-xs"
                    placeholder="搜索名称/表达式/标签"
                    aria-label="搜索知识库"
                    value={kbQuery}
                    onChange={(e) => setKbQuery(e.target.value)}
                    onKeyDown={(e) => { if (e.key === "Enter") searchKnowledge() }}
                  />
                  <select className="h-8 rounded-md border bg-background px-2 text-xs" value={kbCategory} onChange={(e) => setKbCategory(e.target.value)}>
                    <option value="">全部分类</option>
                    {(catalog?.knowledge_categories || []).map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
                  </select>
                  <Input className="h-8 w-24 text-xs" placeholder="标签过滤" value={kbTag} onChange={(e) => setKbTag(e.target.value)} />
                  {(catalog?.knowledge_params || []).filter((p) => p.key === "limit").map((p) => (
                    <div key={p.key} className="flex items-center gap-1">
                      <span className="text-[11px] text-muted-foreground">{p.label}</span>
                      <Input className="h-8 w-20 text-xs" type="number" value={kbCfg.limit ?? p.default}
                        onChange={(e) => setKbCfg({ ...kbCfg, limit: Number(e.target.value) })} />
                    </div>
                  ))}
                  <Button variant="outline" size="sm" aria-label="刷新知识库列表" title="刷新知识库列表" onClick={() => run(loadKnowledge)}><RefreshCw className="h-4 w-4" /></Button>
                  <Button variant="outline" size="sm" onClick={() => run(async () => {
                    const d = await api.knowledgeStats()
                    setKbStats(d.stats || null)
                  })}>刷新统计</Button>
                  <Button variant="outline" size="sm" onClick={searchKnowledge}><Search className="mr-1 h-4 w-4" />搜索</Button>
                  <Button variant="outline" size="sm" onClick={() => run(async () => {
                    const d = await api.knowledgeExport()
                    setExportMd(d.markdown || "")
                  }, "已生成 Markdown 导出")}><Download className="mr-1 h-4 w-4" />导出</Button>
                </div>
              </CardHeader>
              <CardContent className="space-y-2">
                {kbStats && (
                  <div className="rounded-md bg-muted/40 p-2 text-[11px]">
                    总数={kbStats.total}·累计使用={kbStats.total_usage}·分类分布={JSON.stringify(kbStats.by_category)}·高频标签={JSON.stringify(kbStats.top_tags)}
                  </div>
                )}
                <div className="overflow-auto">
                  <Table>
                    <TableHeader><TableRow>
                      <TableHead>名称</TableHead><TableHead>表达式</TableHead><TableHead>分类</TableHead>
                      <TableHead>标签</TableHead><TableHead>来源</TableHead><TableHead>说明</TableHead>
                      <TableHead>指标</TableHead><TableHead>使用次数</TableHead><TableHead>更新时间</TableHead><TableHead />
                    </TableRow></TableHeader>
                    <TableBody>
                      {kbItems.map((item) => (
                        <TableRow key={item.id}>
                          <TableCell className="text-xs">{item.name}</TableCell>
                          <TableCell className="max-w-[200px] truncate font-mono text-[11px]">{item.expression}</TableCell>
                          <TableCell><Badge variant="secondary">{item.category}</Badge></TableCell>
                          <TableCell className="text-[11px]">{(item.tags || []).join(", ")}</TableCell>
                          <TableCell className="text-[11px]">{item.source}</TableCell>
                          <TableCell className="max-w-[140px] truncate text-[11px]">{item.description}</TableCell>
                          <TableCell className="max-w-[120px] truncate font-mono text-[11px]">{JSON.stringify(item.metrics || {})}</TableCell>
                          <TableCell className="text-xs">{item.usage_count}</TableCell>
                          <TableCell className="text-[11px]">{item.updated_at}</TableCell>
                          <TableCell>
                            <div className="flex gap-1">
                              <Button variant="ghost" size="sm" onClick={() => {
                                setEditingId(item.id)
                                setKbForm({
                                  name: item.name || "", expression: item.expression || "",
                                  category: item.category || "other", tags: (item.tags || []).join(","),
                                  description: item.description || "", source: item.source || "manual",
                                  metrics: JSON.stringify(item.metrics || {}),
                                })
                              }}>编辑</Button>
                              <Button variant="ghost" size="icon" aria-label={`删除因子 ${item.name}`} onClick={() => setConfirm({
                                title: "删除知识库条目",
                                description: `确定删除「${item.name}」？该操作不可撤销。`,
                                confirmLabel: "删除",
                                onConfirm: async () => {
                                  await api.knowledgeDelete(item.id)
                                  await loadKnowledge()
                                  setConfirm(null)
                                  toast.success("条目已删除", item.name)
                                },
                              })}><Trash2 className="h-4 w-4" /></Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
                {kbItems.length === 0 && <p className="text-xs text-muted-foreground">暂无条目，先在上方添加或从因子池导入。</p>}
                {exportMd && <Textarea className="min-h-[140px] font-mono text-[11px]" readOnly value={exportMd} />}
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="gov">
          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="text-base">公司行为复权</CardTitle>
                <CardDescription>拆股/送转/现金分红/配股事件应用到已上传数据并另存为新文件</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2">
                <Label className="text-xs">数据文件名（留空=示例数据）</Label>
                <Input className="h-8 text-xs" placeholder="如 my_data.csv" value={govFile} onChange={(e) => setGovFile(e.target.value)} />
                <Label className="text-xs">公司行为事件 JSON</Label>
                <Textarea className="min-h-[100px] font-mono text-[11px]" value={actionsText} onChange={(e) => setActionsText(e.target.value)} />
                <ParamsGrid params={catalog?.governance_params?.filter((p) => p.key !== "universe_adjustment")} values={govCfg} onChange={setGovCfg} />
                <Button size="sm" onClick={() => run(async () => {
                  const d = await api.corporateActionsApply({
                    filename: govFile,
                    actions: JSON.parse(actionsText),
                    method: govCfg.corporate_method || "forward",
                    output: govCfg.output || "",
                  })
                  setGovResult(d)
                }, "公司行为复权完成")}>应用复权</Button>
                {govResult && <JsonBlock value={govResult} title="复权输出" />}
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="text-base">历史股票池与幸存者偏差校正</CardTitle>
                <CardDescription>按 point-in-time 股票池过滤面板，保留退市标的历史区间</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2">
                <Label className="text-xs">历史股票池 JSON（symbol / list_date / delist_date）</Label>
                <Textarea className="min-h-[100px] font-mono text-[11px]" value={universeText} onChange={(e) => setUniverseText(e.target.value)} />
                <div className="flex items-center gap-2">
                  <Label className="text-xs">股票池复权方式</Label>
                  <select className="h-8 rounded-md border bg-background px-2 text-xs"
                    value={govCfg.universe_adjustment || "forward"}
                    onChange={(e) => setGovCfg({ ...govCfg, universe_adjustment: e.target.value })}>
                    {((catalog?.governance_params || []).find((p) => p.key === "universe_adjustment")?.options || ["forward", "backward"]).map((o) => (
                      <option key={o} value={o}>{o}</option>
                    ))}
                  </select>
                </div>
                <Button size="sm" onClick={() => run(async () => {
                  const d = await api.universeApply({
                    filename: govFile,
                    universe: JSON.parse(universeText),
                    actions: JSON.parse(actionsText),
                    adjustment: govCfg.universe_adjustment || "forward",
                    output: govCfg.output || "",
                  })
                  setPitResult(d)
                }, "历史股票池构建完成")}>应用股票池</Button>
                {pitResult && <JsonBlock value={pitResult} title="股票池输出与偏差报告" />}
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="queue">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle className="text-base">异步任务队列</CardTitle>
                <CardDescription>
                  优先级队列 + 有界并发；配置 workers={catalog?.queue_config?.max_workers} / max_size={catalog?.queue_config?.max_size} / types={(catalog?.queue_config?.types || []).join(",")}；
                  队列状态 总任务 {queue?.stats?.total ?? 0}，排队 {queue?.stats?.queued ?? 0}，运行中 {queue?.stats?.running ?? 0}，上限 {queue?.stats?.max_size ?? "—"}，worker {queue?.stats?.workers ?? "—"}，状态计数 {JSON.stringify(queue?.stats?.counts || {})}，支持类型 {(queue?.stats?.types || []).join(",")}
                </CardDescription>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" size="sm" onClick={() => run(loadQueue)}><RefreshCw className="mr-1 h-4 w-4" />刷新</Button>
                <Button size="sm" onClick={() => run(async () => {
                  const jobType = queueCfg.job_type || "robustness"
                  let payload: any = {}
                  if (jobType === "robustness") {
                    payload = {
                      returns: returnsText.trim() ? JSON.parse(returnsText) : sampleReturns(),
                      n_trials: Number(robustCfg.n_trials ?? 1),
                      n_splits: Number(robustCfg.n_splits ?? 8),
                      annualization: Number(robustCfg.annualization ?? 252),
                      max_combinations: Number(robustCfg.max_combinations ?? 2000),
                    }
                  } else if (jobType === "backtest") {
                    const params: Record<string, any> = {}
                    ;(catalog?.backtest_params || []).forEach((p) => { params[p.key] = p.default })
                    payload = { expression: "", data: "", params }
                  }
                  await api.queueSubmit({ job_type: jobType, payload, priority: Number(queueCfg.priority ?? 0) })
                  await loadQueue()
                }, "异步任务已提交")}><Play className="mr-1 h-4 w-4" />提交异步稳健性任务</Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-3">
              <ParamsGrid params={catalog?.queue_params} values={queueCfg} onChange={setQueueCfg} />
              <div className="overflow-auto">
                <Table>
                  <TableHeader><TableRow>
                    <TableHead>ID</TableHead><TableHead>类型</TableHead><TableHead>状态</TableHead>
                    <TableHead>优先级</TableHead><TableHead>进度</TableHead><TableHead>取消请求</TableHead>
                    <TableHead>创建时间</TableHead><TableHead>开始时间</TableHead><TableHead>结束时间</TableHead><TableHead />
                  </TableRow></TableHeader>
                  <TableBody>
                    {(queue?.jobs || []).map((j: any) => (
                      <TableRow key={j.id}>
                        <TableCell className="font-mono text-[11px]">{j.id}</TableCell>
                        <TableCell className="text-xs">{j.type}</TableCell>
                        <TableCell><Badge variant={j.status === "failed" ? "destructive" : "secondary"}>{j.status}</Badge></TableCell>
                        <TableCell className="text-xs">{j.priority}</TableCell>
                        <TableCell className="text-xs">{j.progress}</TableCell>
                        <TableCell className="text-xs">{j.cancel_requested ? "是" : "否"}</TableCell>
                        <TableCell className="text-[11px]">{j.created_at}</TableCell>
                        <TableCell className="text-[11px]">{j.started_at || "—"}</TableCell>
                        <TableCell className="text-[11px]">{j.finished_at || "—"}</TableCell>
                        <TableCell>
                          <div className="flex gap-1">
                            <Button variant="ghost" size="sm" onClick={() => run(async () => {
                              const d = await api.queueJob(j.id)
                              setJobDetail(d.job)
                            })}>详情</Button>
                            {["queued", "running"].includes(j.status) && (
                              <Button variant="ghost" size="sm" onClick={() => run(async () => { await api.queueCancel(j.id); await loadQueue() }, "已请求取消任务")}>取消</Button>
                            )}
                          </div>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              {(queue?.jobs || []).length === 0 && <p className="text-xs text-muted-foreground">暂无队列任务。</p>}
              {jobDetail && (
                <div className="space-y-1 rounded-md border p-2">
                  <div className="text-xs font-medium">任务 {jobDetail.id} 输出</div>
                  <pre className="overflow-auto rounded bg-muted/40 p-2 font-mono text-[11px]">{JSON.stringify(jobDetail, null, 2)}</pre>
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="exp">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <div>
                <CardTitle className="text-base">实验注册表（experiment.json）</CardTitle>
                <CardDescription>
                  只读浏览训练运行产出的实验清单：状态、参数指纹、数据集指纹与结果。
                  共 {expData?.total ?? 0} 条，状态计数 {JSON.stringify(expData?.counts || {})}
                </CardDescription>
              </div>
              <Button variant="outline" size="sm" onClick={() => run(async () => {
                const d = await api.experimentsList({
                  limit: expCfg.limit ?? 50,
                  status: expCfg.status || undefined,
                  query: expCfg.query || undefined,
                })
                setExpData(d)
              })}><RefreshCw className="mr-1 h-4 w-4" />刷新实验列表</Button>
            </CardHeader>
            <CardContent className="space-y-3">
              <ParamsGrid params={catalog?.experiment_params} values={expCfg} onChange={setExpCfg} />
              <div className="overflow-auto">
                <Table>
                  <TableHeader><TableRow>
                    <TableHead>运行目录</TableHead><TableHead>状态</TableHead>
                    <TableHead>开始时间</TableHead><TableHead>结束时间</TableHead>
                    <TableHead>算法 / 口径</TableHead><TableHead>参数指纹</TableHead>
                    <TableHead>结果 / 错误</TableHead><TableHead />
                  </TableRow></TableHeader>
                  <TableBody>
                    {(expData?.items || []).map((e: any) => (
                      <TableRow key={e.path}>
                        <TableCell className="font-mono text-[11px]">{e.run_dir}</TableCell>
                        <TableCell><Badge variant={e.status === "failed" ? "destructive" : "secondary"}>{e.status || "unknown"}</Badge></TableCell>
                        <TableCell className="text-[11px]">{e.started_at || "—"}</TableCell>
                        <TableCell className="text-[11px]">{e.finished_at || "—"}</TableCell>
                        <TableCell className="text-xs">{e.parameters?.algorithm || "—"} / {e.parameters?.mode || "—"}</TableCell>
                        <TableCell className="font-mono text-[10px]">{String(e.fingerprints?.parameters_sha256 || "").slice(0, 12)}</TableCell>
                        <TableCell className="max-w-[220px] truncate text-[11px]">
                          {e.error || (e.result ? JSON.stringify(e.result).slice(0, 120) : "—")}
                        </TableCell>
                        <TableCell>
                          <Button variant="ghost" size="sm" onClick={() => run(async () => {
                            const d = await api.experimentDetail(e.path)
                            setExpDetail(d)
                          })}>详情</Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              {(expData?.items || []).length === 0 && (
                <p className="text-xs text-muted-foreground">暂无实验记录（运行 RL 训练后会在 out 目录生成 experiment.json）。</p>
              )}
              {expDetail && <JsonBlock value={expDetail} title={`实验详情：${expDetail.path}`} />}
              {expData && <JsonBlock value={expData} title="实验列表完整输出 JSON" />}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  )
}
