import * as React from "react"
import { Info, Check, X, Clock, Database } from "lucide-react"
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer, Cell, ReferenceLine } from "recharts"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table"
import { api } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { toast } from "@/components/Toast"
import { JsonBlock } from "@/components/ParamControls"
import { pnlColorClass, pnlColorHex, formatIC } from "@/lib/utils"

/**
 * 图表纳入口径（纯函数，供组件与测试共用）：
 * IC 图纳入「非 Naive 且 IC/RankIC 任一有真实值」的方法；Naive 恒定信号 IC=0 画柱会被误读为最差，故排除。
 * 收益图纳入「总收益/最大回撤任一有真实值」的方法，避免只有单一指标的方法被隐藏。
 */
export function icChartMethods(items: any[]): any[] {
  return items.filter((d) => d.tag !== "naive" && (typeof d.ic === "number" || typeof d.rank_ic === "number"))
}

export function returnChartMethods(items: any[]): any[] {
  return items.filter((d) => typeof d.total_return === "number" || typeof d.max_drawdown === "number")
}

const METHOD_META: Record<string, { full: string; desc: string; pros: string; cons: string }> = {
  single_asset: { full: "强化学习 RL (PPO)", desc: "MaskablePPO 逐 token 构建表达式，按因子池组合表现给奖励，支持换脑子(LSTM/Transformer)", pros: "目标端到端、发现互补因子", cons: "需大量训练步数" },
  gp: { full: "遗传规划 GP (官方 gplearn)", desc: "官方 SymbolicRegressor 做符号回归：预计算时序特征→进化(pearson=IC)→表达式树翻译入池", pros: "官方实现、无需自研循环", cons: "窗口预计算固定、表达式可能冗长" },
  llm: { full: "纯 LLM 迭代", desc: "大模型迭代生成/改写因子；无 API key 时用内置启发式提案器", pros: "引入先验知识、无需外网也能跑", cons: "真实 API 慢、无 key 时表达力有限" },
  alpha158_lgbm: { full: "Alpha158 + LightGBM ★基线", desc: "158 个手工因子作特征训练 LightGBM 预测未来收益，是你需要超越的强对手", pros: "监督学习、样本外 IC 与挖掘同口径可直接比", cons: "固定因子集，非符号挖掘；训练集易过拟合" },
  naive: { full: "Naive 买入持有 ★基线", desc: "样本外起点买入后一直不动、不预测不调仓；恒定信号 IC 恒为 0，用收益/夏普/最大回撤衡量『不折腾』的下限", pros: "零参数、最朴素，任何策略应先跑赢它", cons: "无预测能力，只能作收益下限参照，不能用 IC 比较" },
}

export default function Compare() {
  const [data, setData] = React.useState<any[]>([])
  const [note, setNote] = React.useState("")
  const [loading, setLoading] = React.useState(true)
  const [error, setError] = React.useState("")

  const load = React.useCallback(() => {
    setLoading(true)
    setError("")
    api.compare()
      .then((d) => { setData(d.items || []); setNote(d.note) })
      .catch((e) => { const msg = e?.message || "方法对比加载失败"; setError(msg); toast.error("方法对比加载失败", msg) })
      .finally(() => setLoading(false))
  }, [])
  React.useEffect(() => { load() }, [load])
  const chartData = icChartMethods(data)
  const returnData = returnChartMethods(data)
  const lgbm = data.find((d) => d.tag === "alpha158_lgbm")

  return (
    <div className="space-y-4">
      <div className="flex items-start gap-2 rounded-lg border bg-muted/30 p-3 text-xs text-muted-foreground">
        <Info className="mt-0.5 h-4 w-4 shrink-0" />
        <span className="flex-1">{error ? `加载失败：${error}` : note || (loading ? "加载中…" : "—")}</span>
        {error && <Button size="sm" variant="outline" onClick={load}>重试</Button>}
      </div>

      {!data.some((d) => d.has_real_data || d.tag === "naive") ? (
        <Card>
          <CardContent className="flex flex-col items-center justify-center gap-2 py-16 text-center">
            <Info className="h-10 w-10 text-muted-foreground" />
            <p className="text-sm font-medium">暂无真实训练产物可供对比</p>
            <p className="mt-1 max-w-md text-xs text-muted-foreground">
              下方指标全部来自实际运行结果。请先在「因子挖掘」页运行任务，产物落盘后此处自动显示各方法的真实样本外指标。
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">IC / RankIC 对比（实测）</CardTitle>
              <CardDescription>取自真实训练产物的样本外指标；未运行的方法不显示。Naive 恒定信号无 IC，未纳入</CardDescription>
            </CardHeader>
            <CardContent className="pl-2">
              {chartData.length === 0 ? (
                <div className="flex h-[300px] flex-col items-center justify-center gap-2 text-center">
                  <Info className="h-8 w-8 text-muted-foreground" />
                  <p className="text-sm font-medium">暂无 IC 实测数据</p>
                  <p className="max-w-[240px] text-xs text-muted-foreground">已运行的方法未落盘 IC / RankIC，运行挖掘后自动显示</p>
                </div>
              ) : (
                <div className="h-[300px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={chartData} margin={{ left: 8, right: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#eee" />
                      <XAxis dataKey="method" tick={{ fontSize: 9 }} interval={0} />
                      <YAxis tick={{ fontSize: 10 }} />
                      <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8 }} formatter={(v: any) => formatIC(v)} />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      {lgbm && typeof lgbm.ic === "number" && <ReferenceLine y={lgbm.ic} stroke="#c2410c" strokeDasharray="4 3" label={{ value: "LGBM 基线（实测）", position: "right", fill: "#c2410c", fontSize: 9 }} />}
                      <Bar dataKey="ic" name="IC" radius={[4, 4, 0, 0]} isAnimationActive={false}>
                        {chartData.map((d, i) => <Cell key={i} fill={d.color} />)}
                      </Bar>
                      <Bar dataKey="rank_ic" name="RankIC" radius={[4, 4, 0, 0]} fillOpacity={0.5} isAnimationActive={false}>
                        {chartData.map((d, i) => <Cell key={i} fill={d.color} />)}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">总收益率 / 最大回撤（实测）</CardTitle>
              <CardDescription>样本外净值口径，与回测页一致；涨红跌绿。仅显示有真实产物的方法</CardDescription>
            </CardHeader>
            <CardContent className="pl-2">
              {returnData.length === 0 ? (
                <div className="flex h-[300px] flex-col items-center justify-center gap-2 text-center">
                  <Info className="h-8 w-8 text-muted-foreground" />
                  <p className="text-sm font-medium">暂无收益实测数据</p>
                  <p className="max-w-[240px] text-xs text-muted-foreground">已运行的方法未落盘净值指标，运行回测后自动显示</p>
                </div>
              ) : (
                <div className="h-[300px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={returnData} margin={{ left: 8, right: 8 }}>
                      <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#eee" />
                      <XAxis dataKey="method" tick={{ fontSize: 9 }} interval={0} />
                      <YAxis tick={{ fontSize: 10 }} tickFormatter={(v) => `${(v * 100).toFixed(0)}%`} />
                      <Tooltip contentStyle={{ fontSize: 12, borderRadius: 8 }} formatter={(v: any, n: any) => [`${(v * 100).toFixed(1)}%`, n]} />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Bar dataKey="total_return" name="总收益率" radius={[4, 4, 0, 0]} isAnimationActive={false}>
                        {returnData.map((d, i) => <Cell key={i} fill={pnlColorHex(d.total_return)} />)}
                      </Bar>
                      <Bar dataKey="max_drawdown" name="最大回撤" radius={[0, 0, 4, 4]} isAnimationActive={false}>
                        {returnData.map((d, i) => <Cell key={i} fill="#94a3b8" />)}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">方法特性矩阵</CardTitle>
          <CardDescription>速度、数据依赖、适用面为方法固有特性；IC/收益/回撤为真实产物值，未运行显示「—」</CardDescription>
        </CardHeader>
        <CardContent className="overflow-auto">
          <Table>
            <TableHeader><TableRow>
              <TableHead>方法</TableHead><TableHead>类别</TableHead><TableHead>速度</TableHead><TableHead>单标的</TableHead><TableHead>横截面</TableHead>
              <TableHead className="text-right">IC</TableHead><TableHead className="text-right">RankIC</TableHead><TableHead className="text-right">总收益率</TableHead><TableHead className="text-right">最大回撤</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {data.map((d) => (
                <TableRow key={d.tag}>
                  <TableCell className="text-xs font-medium">
                    <span className="mr-1.5 inline-block h-2 w-2 rounded-full" style={{ background: d.color }} />{d.method}
                  </TableCell>
                  <TableCell>
                    <Badge variant={d.is_baseline ? "secondary" : "info"} className="text-[10px]">
                      {d.is_baseline ? "基线" : "挖掘"}
                    </Badge>
                  </TableCell>
                  <TableCell><Badge variant={d.speed === "快" ? "success" : d.speed === "慢" ? "warning" : "info"} className="text-[10px]"><Clock className="mr-1 h-3 w-3" />{d.speed}</Badge></TableCell>
                  <TableCell>{d.single_asset ? <Check className="h-4 w-4 text-emerald-500" /> : <X className="h-4 w-4 text-red-500" />}</TableCell>
                  <TableCell>{d.cross_section ? <Check className="h-4 w-4 text-emerald-500" /> : <X className="h-4 w-4 text-red-500" />}</TableCell>
                  <TableCell className="text-right font-mono text-xs">{d.tag === "naive" ? "— (恒定信号)" : formatIC(d.ic)}</TableCell>
                  <TableCell className="text-right font-mono text-xs">{d.tag === "naive" ? "— (恒定信号)" : formatIC(d.rank_ic)}</TableCell>
                  <TableCell className={`text-right font-mono text-xs ${pnlColorClass(d.total_return)}`}>{d.total_return !== undefined ? `${(d.total_return * 100).toFixed(1)}%` : "—"}</TableCell>
                  <TableCell className="text-right font-mono text-xs">{d.max_drawdown !== undefined ? `${(d.max_drawdown * 100).toFixed(1)}%` : "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">完整对比输出</CardTitle>
          <CardDescription>后端返回的方法元数据与全部指标字段</CardDescription>
        </CardHeader>
        <CardContent>
          <JsonBlock value={{ note, items: data }} title="展开 JSON" />
        </CardContent>
      </Card>

      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        {data.map((d) => {
          const meta = METHOD_META[d.tag] || { full: d.method, desc: "", pros: "", cons: "" }
          return (
            <Card key={d.tag}>
              <CardHeader>
                <div className="flex items-center gap-2">
                  <span className="h-3 w-3 rounded-full" style={{ background: d.color }} />
                  <CardTitle className="text-sm">{meta.full}</CardTitle>
                  <Badge variant={d.is_baseline ? "secondary" : "info"} className="ml-auto text-[10px]">
                    {d.is_baseline ? "基线 · 对照" : "挖掘"}
                  </Badge>
                </div>
                <CardDescription className="text-xs">{meta.desc}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                <div className="flex gap-2 rounded-md bg-emerald-50 p-2 text-emerald-700">
                  <Check className="mt-0.5 h-3.5 w-3.5 shrink-0" /><span><b>优势：</b>{meta.pros}</span>
                </div>
                <div className="flex gap-2 rounded-md bg-amber-50 p-2 text-amber-700">
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" /><span><b>注意：</b>{meta.cons}</span>
                </div>
                <div className="flex items-center gap-1.5 pt-1 text-muted-foreground">
                  <Database className="h-3.5 w-3.5" />
                  {d.cross_section
                    ? "CSV/Parquet 单标的 + long 面板横截面"
                    : d.needs_qlib ? "需要 Qlib 行情数据" : "无需 Qlib，CSV/Parquet 即可"}
                </div>
              </CardContent>
            </Card>
          )
        })}
      </div>
    </div>
  )
}
