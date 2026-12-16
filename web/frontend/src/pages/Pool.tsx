import * as React from "react"
import { useNavigate } from "react-router-dom"
import { Layers3, Trophy, Activity, RefreshCw, ChevronRight, TrendingUp, TrendingDown } from "lucide-react"
import { BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, Cell } from "recharts"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table"
import { api } from "@/lib/api"
import { JsonBlock } from "@/components/ParamControls"
import { toast } from "@/components/Toast"
import { usePersistentState } from "@/lib/usePersistentState"
import { pnlColorClass } from "@/lib/utils"

export default function Pool() {
  const nav = useNavigate()
  const [pools, setPools] = React.useState<any[]>([])
  const [selected, setSelected] = usePersistentState<string>("pool.selected", "")
  const [detail, setDetail] = React.useState<any>(null)
  const [loading, setLoading] = React.useState(false)
  const [listLoading, setListLoading] = React.useState(true)
  const [listError, setListError] = React.useState("")
  const [poolQuery, setPoolQuery] = React.useState("")

  const load = React.useCallback(() => {
    setListLoading(true)
    setListError("")
    api.poolList().then((d) => {
      const list = d.items || []
      setPools(list)
      setSelected((cur) => (cur && list.some((x: any) => x.path === cur) ? cur : (list[0]?.path || "")))
    }).catch((e) => {
      const msg = e?.message || "因子池列表加载失败"
      setListError(msg)
      toast.error("因子池列表加载失败", msg)
    }).finally(() => setListLoading(false))
  }, [])
  React.useEffect(() => { load() }, [load])

  React.useEffect(() => {
    if (!selected) { setDetail(null); return }
    setLoading(true)
    setDetail(null)
    api.poolDetail(selected)
      .then(setDetail)
      .catch((e) => toast.error("因子池详情加载失败", e?.message || String(e)))
      .finally(() => setLoading(false))
  }, [selected])

  const weightData = React.useMemo(
    () => (detail?.rows || []).map((r: any) => ({ name: `α${r.index}`, weight: Math.abs(r.weight || 0), expr: r.expr })),
    [detail]
  )

  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-2"><CardTitle className="text-sm text-muted-foreground">因子池数量</CardTitle><Layers3 className="h-4 w-4 text-muted-foreground" /></CardHeader>
          <CardContent><div className="text-2xl font-bold">{pools.length}</div></CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-2"><CardTitle className="text-sm text-muted-foreground">{detail?.kind === "baseline" ? "样本外 IC（基线）" : "最佳组合 IC"}</CardTitle><Trophy className="h-4 w-4 text-amber-500" /></CardHeader>
          <CardContent>
            <div className="text-2xl font-bold text-emerald-600">{detail?.best_ic ?? "—"}</div>
            <p className="mt-1 text-[10px] text-muted-foreground">{detail?.kind === "baseline" ? "LGBM 基线的样本外 IC，与挖掘同口径" : "挖掘因子池组合的样本外 IC"}</p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-2"><CardTitle className="text-sm text-muted-foreground">样本外总收益率</CardTitle><TrendingUp className="h-4 w-4 text-red-500" /></CardHeader>
          <CardContent>
            <div className={`text-2xl font-bold ${pnlColorClass(detail?.trade_metrics?.total_return)}`}>
              {detail?.trade_metrics?.total_return !== undefined && detail?.trade_metrics?.total_return !== null ? `${(detail.trade_metrics.total_return * 100).toFixed(1)}%` : "—"}
            </div>
            <p className="mt-1 text-[10px] text-muted-foreground">与回测页同口径的真实落盘值</p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-2"><CardTitle className="text-sm text-muted-foreground">最大回撤</CardTitle><TrendingDown className="h-4 w-4 text-slate-500" /></CardHeader>
          <CardContent>
            <div className="text-2xl font-bold text-slate-700">
              {detail?.trade_metrics?.max_drawdown !== undefined && detail?.trade_metrics?.max_drawdown !== null ? `${(detail.trade_metrics.max_drawdown * 100).toFixed(1)}%` : "—"}
            </div>
            <p className="mt-1 text-[10px] text-muted-foreground">越小越好；旧产物无此值显示「—」</p>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="flex flex-row items-center justify-between pb-2"><CardTitle className="text-sm text-muted-foreground">当前池因子数</CardTitle><Activity className="h-4 w-4 text-sky-500" /></CardHeader>
          <CardContent><div className="text-2xl font-bold">{detail?.rows?.length ?? "—"}</div></CardContent>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        <Card className="lg:col-span-3">
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle className="text-base">已保存因子池</CardTitle>
            <Button variant="ghost" size="icon" onClick={load} aria-label="刷新因子池列表" title="刷新"><RefreshCw className="h-4 w-4" /></Button>
          </CardHeader>
          <CardContent>
            <div className="relative mb-2">
              <Input
                className="h-8 text-xs"
                placeholder="按文件名筛选因子池…"
                aria-label="筛选因子池"
                value={poolQuery}
                onChange={(e) => setPoolQuery(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              {listLoading && pools.length === 0 && (
                <div className="space-y-1.5">
                  {Array.from({ length: 3 }).map((_, i) => (
                    <div key={i} className="h-16 animate-pulse rounded-md border bg-muted/40" />
                  ))}
                </div>
              )}
              {listError && (
                <div className="space-y-2 rounded-md border border-red-200 bg-red-50 p-2 text-[11px] text-red-700">
                  <p>{listError}</p>
                  <Button size="sm" variant="outline" onClick={load}>重试</Button>
                </div>
              )}
              {!listLoading && !listError && pools.length === 0 && (
                <div className="rounded-md border border-dashed p-4 text-center">
                  <p className="text-xs font-medium">还没有因子池</p>
                  <p className="mt-1 text-[10px] text-muted-foreground">先运行一次因子挖掘或基线任务</p>
                  <Button size="sm" className="mt-3" onClick={() => nav("/mining")}>去因子挖掘</Button>
                </div>
              )}
              {pools.filter((p) => !poolQuery.trim() || p.name.toLowerCase().includes(poolQuery.trim().toLowerCase())).map((p) => (
                <button key={p.path} onClick={() => setSelected(p.path)} className={`flex w-full items-center gap-2 rounded-md border p-2.5 text-left hover:bg-muted/50 ${selected === p.path ? "border-primary/40 bg-primary/5" : ""}`}>
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-mono text-[11px] font-medium">{p.name}</p>
                    <p className="text-[10px] text-muted-foreground">{p.size} 条 · {p.metric_label ?? "IC"} {p.best_ic}</p>
                    {(p.total_return !== undefined || p.max_drawdown !== undefined) && (
                      <p className="text-[10px] text-muted-foreground">
                        收益 <span className={pnlColorClass(p.total_return)}>{p.total_return !== undefined ? `${(p.total_return * 100).toFixed(1)}%` : "—"}</span>
                        {' · '}回撤 {p.max_drawdown !== undefined ? `${(p.max_drawdown * 100).toFixed(1)}%` : "—"}
                      </p>
                    )}
                  </div>
                  {p.demo && <Badge variant="outline" className="text-[9px]">示例</Badge>}
                  <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                </button>
              ))}
            </div>
          </CardContent>
        </Card>

        <div className="space-y-4 lg:col-span-9">
          {!selected && !listLoading && (
            <Card>
              <CardContent className="flex flex-col items-center justify-center py-16 text-center">
                <Layers3 className="h-10 w-10 text-muted-foreground" />
                <p className="mt-3 text-sm font-medium">暂无可查看的因子池</p>
                <p className="mt-1 text-xs text-muted-foreground">运行一次因子挖掘或基线任务后，产物会出现在这里</p>
                <Button size="sm" className="mt-4" onClick={() => nav("/mining")}>去因子挖掘</Button>
              </CardContent>
            </Card>
          )}
          {detail?.trade_metrics && (
            <Card>
              <CardHeader>
                <CardTitle className="text-base">交易指标</CardTitle>
                <CardDescription>与回测页同口径的样本外收益风险指标（后端 trade_metrics 全部字段）</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="grid gap-2 sm:grid-cols-4">
                  {([
                    ["总收益率", detail.trade_metrics.total_return, true],
                    ["年化收益率", detail.trade_metrics.annual_return, true],
                    ["夏普比率", detail.trade_metrics.sharpe, false],
                    ["最大回撤", detail.trade_metrics.max_drawdown, true],
                  ] as [string, any, boolean][]).map(([label, value, pct]) => (
                    <div key={label} className="rounded-md border p-2">
                      <div className="text-[10px] text-muted-foreground">{label}</div>
                      <div className={`mt-0.5 font-mono text-sm ${pnlColorClass(value)}`}>
                        {value === undefined || value === null ? "—" : pct ? `${(value * 100).toFixed(2)}%` : value}
                      </div>
                    </div>
                  ))}
                </div>
              </CardContent>
            </Card>
          )}

          <Card>
            <CardHeader>
              <CardTitle className="text-base">{detail?.method === "naive" ? "买入持有指标" : detail?.kind === "baseline" ? "基线特征重要性" : "因子明细"}</CardTitle>
              <CardDescription>
                {detail?.name} · {detail?.method === "naive" ? "样本外交易日" : "评估次数"} {detail?.eval_cnt ?? "—"}
                {detail?.note && <span className="mt-1 block text-[10px]">{detail.note}</span>}
              </CardDescription>
            </CardHeader>
            <CardContent>
              {loading ? (
                <div className="space-y-2">
                  {Array.from({ length: 4 }).map((_, i) => (
                    <div key={i} className="h-9 animate-pulse rounded border bg-muted/40" />
                  ))}
                </div>
              ) : (detail?.rows || []).length === 0 ? (
                <p className="py-8 text-center text-sm text-muted-foreground">该因子池暂无明细行</p>
              ) : (
                <div className="overflow-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead className="w-12">#</TableHead>
                        <TableHead>{detail?.method === "naive" ? "指标" : detail?.kind === "baseline" ? "特征" : "表达式"}</TableHead>
                        <TableHead className="text-right">{detail?.method === "naive" ? "数值" : "权重"}</TableHead>
                        <TableHead className="text-right">IC</TableHead>
                        {detail?.kind !== "baseline" && detail?.method !== "naive" && <TableHead className="w-28 text-right">操作</TableHead>}
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {(detail?.rows || []).map((r: any) => (
                        <TableRow key={r.index}>
                          <TableCell className="font-mono text-xs text-muted-foreground">{r.index}</TableCell>
                          <TableCell><code className="text-xs">{r.expr}</code></TableCell>
                          <TableCell className={`text-right font-mono text-xs ${pnlColorClass(r.weight)}`}>{r.weight}</TableCell>
                          <TableCell className="text-right font-mono text-xs">{r.ic}</TableCell>
                          {detail?.kind !== "baseline" && detail?.method !== "naive" && (
                            <TableCell className="text-right">
                              <div className="flex justify-end gap-1">
                                <Button
                                  size="sm" variant="ghost" className="h-7 px-2 text-[11px]"
                                  onClick={() => {
                                    navigator.clipboard?.writeText(r.expr)
                                    toast.success("表达式已复制", r.expr)
                                  }}
                                >复制</Button>
                                <Button
                                  size="sm" variant="ghost" className="h-7 px-2 text-[11px]"
                                  onClick={() => nav("/backtest", { state: { expression: r.expr } })}
                                >回测</Button>
                              </div>
                            </TableCell>
                          )}
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">权重分布</CardTitle>
              <CardDescription>组合中每条因子的绝对权重</CardDescription>
            </CardHeader>
            <CardContent className="pl-2">
              <div className="h-[200px]">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={weightData} margin={{ left: 8, right: 8 }}>
                    <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} width={40} />
                    <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8 }} formatter={(v: any) => [v, "绝对权重"]} />
                    <Bar dataKey="weight" radius={[4, 4, 0, 0]} barSize={32}>
                      {weightData.map((_: any, i: number) => <Cell key={i} fill={["#7c3aed", "#2563eb", "#0891b2", "#ea580c", "#db2777"][i % 5]} />)}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">因子池完整输出</CardTitle>
              <CardDescription>后端 pool/detail 返回的全部字段（含方法、口径说明与指标）</CardDescription>
            </CardHeader>
            <CardContent>
              <JsonBlock value={detail} title="展开 JSON" />
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}
