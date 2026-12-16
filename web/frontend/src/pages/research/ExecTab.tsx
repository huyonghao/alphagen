import * as React from "react"
import { Save, RefreshCw, Play } from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table"
import { api, type ParamDef } from "@/lib/api"
import { initParams, ParamsGrid, JsonBlock } from "@/components/ParamControls"
import { toast } from "@/components/Toast"
import type { TabBaseProps } from "./shared"

export function ExecTab({ catalog, run, askConfirm }: TabBaseProps) {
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

  React.useEffect(() => {
    if (!catalog) return
    setExecCfg(initParams(catalog.execution_params))
    setOrderCfg(initParams(catalog.order_params))
    setCalibCfg(initParams(catalog.calibration_params))
    setValidateCfg(initParams(catalog.market_validate_params))
  }, [catalog])

  React.useEffect(() => {
    api.markets().then((d) => {
      setMarkets(d.items || [])
      setMarketOverrides(d.overrides || {})
    }).catch(() => {})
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

  return (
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
              {marketItem && (
                <ParamsGrid
                  params={marketFields.map((f) => ({
                    ...f,
                    label: f.label + (marketOverrides?.[marketCode] && Object.prototype.hasOwnProperty.call(marketOverrides[marketCode], f.key) ? "（已覆盖）" : ""),
                  }))}
                  values={marketCfg}
                  onChange={setMarketCfg}
                />
              )}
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
              <Button size="sm" variant="outline" onClick={() => askConfirm({
                title: "重置市场规则",
                description: `将清除 ${marketCode} 的自定义覆盖并恢复内置规则，确定继续？`,
                confirmLabel: "确认重置",
                onConfirm: async () => {
                  await api.marketsReset({ code: marketCode })
                  const fresh = await api.markets()
                  setMarkets(fresh.items || [])
                  setMarketOverrides(fresh.overrides || {})
                },
              })}><RefreshCw className="mr-1 h-4 w-4" />重置该市场</Button>
              <Button size="sm" variant="outline" onClick={() => askConfirm({
                title: "重置全部市场规则",
                description: "将清除所有市场的自定义覆盖并恢复内置规则，确定继续？",
                confirmLabel: "确认重置全部",
                onConfirm: async () => {
                  await api.marketsReset({})
                  const fresh = await api.markets()
                  setMarkets(fresh.items || [])
                  setMarketOverrides(fresh.overrides || {})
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
  )
}
