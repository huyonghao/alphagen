import * as React from "react"
import { Play } from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { Badge } from "@/components/ui/badge"
import { api } from "@/lib/api"
import { ParamsGrid, JsonBlock } from "@/components/ParamControls"
import { type TabBaseProps } from "./shared"

type Props = TabBaseProps & {
  returnsText: string
  setReturnsText: React.Dispatch<React.SetStateAction<string>>
  robustCfg: Record<string, any>
  setRobustCfg: React.Dispatch<React.SetStateAction<Record<string, any>>>
}

export function RobustnessTab({ catalog, run, returnsText, setReturnsText, robustCfg, setRobustCfg }: Props) {
  const [robust, setRobust] = React.useState<any>(null)

  const robustPayload = () => ({
    returns: JSON.parse(returnsText),
    n_trials: Number(robustCfg.n_trials ?? 1),
    n_splits: Number(robustCfg.n_splits ?? 8),
    annualization: Number(robustCfg.annualization ?? 252),
    max_combinations: Number(robustCfg.max_combinations ?? 2000),
  })

  return (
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
          <p className="text-[10px] leading-relaxed text-muted-foreground">
            数据须来自真实产物：可从「策略回测」完整输出复制 equity 差分，或粘贴因子池样本外收益序列；本工具不使用任何合成示例数据。
          </p>
          <div className="flex flex-wrap items-end gap-3">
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
  )
}
