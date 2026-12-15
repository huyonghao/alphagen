import * as React from "react"
import { ShieldCheck, Database, BookOpen, Cpu, ListChecks, RefreshCw, Play, Trash2, Download } from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Badge } from "@/components/ui/badge"
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs"
import { api, type Catalog } from "@/lib/api"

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
  const [catalog, setCatalog] = React.useState<Catalog | null>(null)
  const [error, setError] = React.useState("")

  // 稳健性
  const [returnsText, setReturnsText] = React.useState("")
  const [trials, setTrials] = React.useState(4)
  const [robust, setRobust] = React.useState<any>(null)

  // 市场与撮合
  const [markets, setMarkets] = React.useState<any[]>([])
  const [execCfg, setExecCfg] = React.useState<Record<string, any>>({})
  const [order, setOrder] = React.useState({ date: "", symbol: "ASSET", side: "buy", quantity: 100 })
  const [simResult, setSimResult] = React.useState<any>(null)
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
  const [kbForm, setKbForm] = React.useState({ name: "", expression: "", category: "momentum", tags: "", description: "" })
  const [exportMd, setExportMd] = React.useState("")

  // 数据治理
  const [govFile, setGovFile] = React.useState("")
  const [actionsText, setActionsText] = React.useState(JSON.stringify([
    { date: "2020-06-01", action_type: "split", ratio: 2.0 },
  ], null, 2))
  const [universeText, setUniverseText] = React.useState(JSON.stringify([
    { symbol: "A", list_date: "2020-01-01", delist_date: null },
    { symbol: "B", list_date: "2020-01-01", delist_date: "2020-08-01" },
  ], null, 2))
  const [govResult, setGovResult] = React.useState<any>(null)
  const [pitResult, setPitResult] = React.useState<any>(null)

  // 队列
  const [queue, setQueue] = React.useState<any>(null)

  const loadKnowledge = React.useCallback(async () => {
    const d = await api.knowledgeList({ query: kbQuery || undefined })
    setKbItems(d.items || [])
    setKbStats(d.stats || null)
  }, [kbQuery])

  const loadQueue = React.useCallback(async () => {
    const d = await api.queueStatus()
    setQueue(d)
  }, [])

  React.useEffect(() => {
    api.catalog().then((c) => {
      setCatalog(c)
      const p: Record<string, any> = {}
      c.execution_params.forEach((x: any) => { p[x.key] = x.default })
      setExecCfg(p)
    }).catch(() => {})
    api.markets().then((d) => setMarkets(d.items || [])).catch(() => {})
    loadKnowledge().catch(() => {})
    loadQueue().catch(() => {})
  }, [])

  const run = async (fn: () => Promise<void>) => {
    setError("")
    try { await fn() } catch (e: any) { setError(e.message || String(e)) }
  }

  return (
    <div className="space-y-4">
      {error && <div className="rounded-md border border-red-300 bg-red-50 p-2 text-xs text-red-700">{error}</div>}
      <Tabs defaultValue="robust">
        <TabsList className="flex-wrap">
          <TabsTrigger value="robust"><ShieldCheck className="mr-1 h-4 w-4" />稳健性检验</TabsTrigger>
          <TabsTrigger value="exec"><Cpu className="mr-1 h-4 w-4" />市场与撮合</TabsTrigger>
          <TabsTrigger value="kb"><BookOpen className="mr-1 h-4 w-4" />因子知识库</TabsTrigger>
          <TabsTrigger value="gov"><Database className="mr-1 h-4 w-4" />数据治理</TabsTrigger>
          <TabsTrigger value="queue"><ListChecks className="mr-1 h-4 w-4" />异步队列</TabsTrigger>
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
                <div className="flex flex-wrap items-end gap-3">
                  <div>
                    <Label className="text-xs">多重检验次数 n_trials</Label>
                    <Input className="mt-1 h-8 w-28 text-xs" type="number" min={1} value={trials}
                      onChange={(e) => setTrials(Number(e.target.value) || 1)} />
                  </div>
                  <Button size="sm" onClick={() => setReturnsText(JSON.stringify(sampleReturns()))}>填入示例收益</Button>
                  <Button size="sm" disabled={!returnsText.trim()} onClick={() => run(async () => {
                    const parsed = JSON.parse(returnsText)
                    const d = await api.robustnessAnalyze({ returns: parsed, n_trials: trials })
                    setRobust(d.result)
                  })}><Play className="mr-1 h-4 w-4" />运行检验</Button>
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
                    {robust.pbo && (
                      <div className="rounded-md bg-muted/40 p-3 font-mono text-[11px]">
                        分块={robust.pbo.n_splits}·组合={robust.pbo.n_combinations}·退化斜率={robust.pbo.degradation_slope}·均值 IS/OOS Sharpe={robust.pbo.mean_is_sharpe}/{robust.pbo.mean_oos_sharpe}
                      </div>
                    )}
                    <div className="rounded-md bg-muted/40 p-3 font-mono text-[11px]">
                      年化 Sharpe={robust.dsr?.sharpe}·期望最大 Sharpe={robust.dsr?.expected_max_sharpe}·haircut={robust.dsr?.haircut}·偏度={robust.dsr?.skew}·峰度={robust.dsr?.kurtosis}
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="exec">
          <div className="grid gap-4 lg:grid-cols-12">
            <Card className="lg:col-span-5">
              <CardHeader>
                <CardTitle className="text-base">多市场规则</CardTitle>
                <CardDescription>交易单位、涨跌停、费用与结算制度决定撮合结果</CardDescription>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader><TableRow><TableHead>市场</TableHead><TableHead>币种</TableHead><TableHead>结算</TableHead><TableHead>最小单位</TableHead><TableHead>涨跌停</TableHead></TableRow></TableHeader>
                  <TableBody>
                    {markets.map((m) => (
                      <TableRow key={m.code}>
                        <TableCell className="text-xs font-medium">{m.name} ({m.code})</TableCell>
                        <TableCell className="text-xs">{m.currency}</TableCell>
                        <TableCell className="text-xs">{m.settlement}</TableCell>
                        <TableCell className="text-xs">{m.lot_size}</TableCell>
                        <TableCell className="text-xs">{m.price_limit_pct != null ? `${(m.price_limit_pct * 100).toFixed(0)}%` : "无"}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
            <Card className="lg:col-span-7">
              <CardHeader>
                <CardTitle className="text-base">撮合模拟</CardTitle>
                <CardDescription>市价/限价、部分成交、滑点、平方根冲击、佣金与印花税（默认用示例或已上传数据）</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {catalog?.execution_params && (
                  <div className="flex flex-wrap gap-3">
                    {catalog.execution_params.filter((p) => p.type === "float" || p.type === "select").map((p) => (
                      <div key={p.key}>
                        <Label className="text-[11px]">{p.label}</Label>
                        {p.type === "select" ? (
                          <select className="mt-1 block h-8 rounded-md border bg-background px-2 text-xs"
                            value={String(execCfg[p.key] ?? p.default)}
                            onChange={(e) => setExecCfg({ ...execCfg, [p.key]: e.target.value })}>
                            {p.options?.map((o) => <option key={o} value={o}>{o}</option>)}
                          </select>
                        ) : (
                          <Input className="mt-1 h-8 w-24 text-xs" type="number" step={p.step ?? 0.01}
                            value={execCfg[p.key] ?? p.default}
                            onChange={(e) => setExecCfg({ ...execCfg, [p.key]: Number(e.target.value) })} />
                        )}
                      </div>
                    ))}
                  </div>
                )}
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <div><Label className="text-[11px]">日期(空=首日)</Label><Input className="mt-1 h-8 text-xs" value={order.date} onChange={(e) => setOrder({ ...order, date: e.target.value })} /></div>
                  <div><Label className="text-[11px]">方向</Label>
                    <select className="mt-1 block h-8 w-full rounded-md border bg-background px-2 text-xs" value={order.side} onChange={(e) => setOrder({ ...order, side: e.target.value })}>
                      <option value="buy">买入</option><option value="sell">卖出</option>
                    </select></div>
                  <div><Label className="text-[11px]">数量</Label><Input className="mt-1 h-8 text-xs" type="number" value={order.quantity} onChange={(e) => setOrder({ ...order, quantity: Number(e.target.value) })} /></div>
                  <div className="flex items-end"><Button size="sm" onClick={() => run(async () => {
                    const payload: any = { orders: order.date ? [order] : [], config: execCfg }
                    if (calibResult) payload.impact_params = calibResult
                    const d = await api.executionSimulate(payload)
                    setSimResult(d.result)
                  })}><Play className="mr-1 h-4 w-4" />模拟撮合</Button></div>
                </div>
                {simResult && (
                  <div className="space-y-2 rounded-md border p-3 text-[11px]">
                    <div className="flex flex-wrap gap-3">
                      <span>成交 {simResult.summary.n_fills}/{simResult.summary.n_orders}</span>
                      <span>成交额 {simResult.summary.notional}</span>
                      <span>费用 {simResult.summary.total_fees}</span>
                      <span>冲击成本 {simResult.summary.impact_cost}</span>
                      <span>滑点成本 {simResult.summary.slippage_cost}</span>
                      <span>成交率 {(simResult.summary.fill_ratio * 100).toFixed(1)}%</span>
                    </div>
                    <Table>
                      <TableHeader><TableRow><TableHead>日期</TableHead><TableHead>方向</TableHead><TableHead>数量</TableHead><TableHead>成交价</TableHead><TableHead>参与率</TableHead><TableHead>冲击bps</TableHead></TableRow></TableHeader>
                      <TableBody>{simResult.fills.map((f: any, i: number) => (
                        <TableRow key={i}><TableCell>{f.date}</TableCell><TableCell>{f.side}</TableCell><TableCell>{f.quantity}</TableCell><TableCell>{f.price}</TableCell><TableCell>{f.participation}</TableCell><TableCell>{f.impact_bps}</TableCell></TableRow>
                      ))}</TableBody>
                    </Table>
                  </div>
                )}
              </CardContent>
            </Card>
            <Card className="lg:col-span-12">
              <CardHeader>
                <CardTitle className="text-base">市场冲击模型标定</CardTitle>
                <CardDescription>输入成交明细 JSON（participation 与 slippage_bps），最小二乘拟合平方根冲击模型</CardDescription>
              </CardHeader>
              <CardContent className="grid gap-3 md:grid-cols-2">
                <Textarea className="min-h-[120px] font-mono text-[11px]" value={tradesText} onChange={(e) => setTradesText(e.target.value)} />
                <div className="space-y-2">
                  <Button size="sm" onClick={() => run(async () => {
                    const d = await api.executionCalibrate({ trades: JSON.parse(tradesText) })
                    setCalibResult(d.result)
                  })}><Play className="mr-1 h-4 w-4" />标定模型</Button>
                  {calibResult && (
                    <div className="rounded-md bg-muted/40 p-3 font-mono text-[11px]">
                      eta={calibResult.eta} gamma={calibResult.gamma} alpha={calibResult.alpha} R²={calibResult.r2} n={calibResult.n_obs}
                    </div>
                  )}
                </div>
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        <TabsContent value="kb">
          <div className="grid gap-4 lg:grid-cols-12">
            <Card className="lg:col-span-5">
              <CardHeader>
                <CardTitle className="text-base">新增因子条目</CardTitle>
                <CardDescription>沉淀表达式、分类、标签与实测指标（共 {kbStats?.total ?? 0} 条）</CardDescription>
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
                <Input className="h-8 text-xs" placeholder="说明（可选）" value={kbForm.description} onChange={(e) => setKbForm({ ...kbForm, description: e.target.value })} />
                <Button size="sm" onClick={() => run(async () => {
                  await api.knowledgeAdd(kbForm)
                  setKbForm({ name: "", expression: "", category: kbForm.category, tags: "", description: "" })
                  await loadKnowledge()
                })}>加入知识库</Button>
              </CardContent>
            </Card>
            <Card className="lg:col-span-7">
              <CardHeader className="flex flex-row items-center justify-between">
                <CardTitle className="text-base">因子列表</CardTitle>
                <div className="flex items-center gap-2">
                  <Input className="h-8 w-40 text-xs" placeholder="搜索名称/表达式/标签" value={kbQuery} onChange={(e) => setKbQuery(e.target.value)} />
                  <Button variant="outline" size="sm" onClick={() => run(loadKnowledge)}><RefreshCw className="h-4 w-4" /></Button>
                  <Button variant="outline" size="sm" onClick={() => run(async () => {
                    const d = await api.knowledgeExport()
                    setExportMd(d.markdown || "")
                  })}><Download className="mr-1 h-4 w-4" />导出</Button>
                </div>
              </CardHeader>
              <CardContent className="space-y-2">
                <Table>
                  <TableHeader><TableRow><TableHead>名称</TableHead><TableHead>表达式</TableHead><TableHead>分类</TableHead><TableHead>标签</TableHead><TableHead /></TableRow></TableHeader>
                  <TableBody>
                    {kbItems.map((item) => (
                      <TableRow key={item.id}>
                        <TableCell className="text-xs">{item.name}</TableCell>
                        <TableCell className="max-w-[220px] truncate font-mono text-[11px]">{item.expression}</TableCell>
                        <TableCell><Badge variant="secondary">{item.category}</Badge></TableCell>
                        <TableCell className="text-[11px]">{(item.tags || []).join(", ")}</TableCell>
                        <TableCell>
                          <Button variant="ghost" size="icon" onClick={() => run(async () => {
                            await api.knowledgeDelete(item.id)
                            await loadKnowledge()
                          })}><Trash2 className="h-4 w-4" /></Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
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
                <Button size="sm" onClick={() => run(async () => {
                  const d = await api.corporateActionsApply({
                    filename: govFile, actions: JSON.parse(actionsText), method: "forward",
                  })
                  setGovResult(d)
                })}>应用复权</Button>
                {govResult && <pre className="overflow-auto rounded-md bg-muted/40 p-2 text-[11px]">{JSON.stringify(govResult, null, 2)}</pre>}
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
                <Button size="sm" onClick={() => run(async () => {
                  const d = await api.universeApply({
                    filename: govFile, universe: JSON.parse(universeText), actions: JSON.parse(actionsText), adjustment: "forward",
                  })
                  setPitResult(d)
                })}>应用股票池</Button>
                {pitResult && <pre className="overflow-auto rounded-md bg-muted/40 p-2 text-[11px]">{JSON.stringify(pitResult, null, 2)}</pre>}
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
                  优先级队列 + 有界并发；当前排队 {queue?.stats?.queued ?? 0}，运行中 {queue?.stats?.running ?? 0}，总任务 {queue?.stats?.total ?? 0}
                </CardDescription>
              </div>
              <div className="flex gap-2">
                <Button variant="outline" size="sm" onClick={() => run(loadQueue)}><RefreshCw className="mr-1 h-4 w-4" />刷新</Button>
                <Button size="sm" onClick={() => run(async () => {
                  await api.queueSubmit({ job_type: "robustness", payload: { returns: sampleReturns(), n_trials: 4 }, priority: 1 })
                  await loadQueue()
                })}><Play className="mr-1 h-4 w-4" />提交异步稳健性任务</Button>
              </div>
            </CardHeader>
            <CardContent>
              <Table>
                <TableHeader><TableRow><TableHead>ID</TableHead><TableHead>类型</TableHead><TableHead>状态</TableHead><TableHead>优先级</TableHead><TableHead>创建时间</TableHead><TableHead /></TableRow></TableHeader>
                <TableBody>
                  {(queue?.jobs || []).map((j: any) => (
                    <TableRow key={j.id}>
                      <TableCell className="font-mono text-[11px]">{j.id}</TableCell>
                      <TableCell className="text-xs">{j.type}</TableCell>
                      <TableCell><Badge variant={j.status === "failed" ? "destructive" : "secondary"}>{j.status}</Badge></TableCell>
                      <TableCell className="text-xs">{j.priority}</TableCell>
                      <TableCell className="text-[11px]">{j.created_at}</TableCell>
                      <TableCell>
                        {["queued", "running"].includes(j.status) && (
                          <Button variant="ghost" size="sm" onClick={() => run(async () => { await api.queueCancel(j.id); await loadQueue() })}>取消</Button>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              {(queue?.jobs || []).length === 0 && <p className="text-xs text-muted-foreground">暂无队列任务。</p>}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  )
}
