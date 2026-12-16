import * as React from "react"
import { RefreshCw } from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table"
import { api } from "@/lib/api"
import { initParams, ParamsGrid, JsonBlock } from "@/components/ParamControls"
import type { TabBaseProps } from "./shared"

export function ExpTab({ catalog, run }: TabBaseProps) {
  const [expCfg, setExpCfg] = React.useState<Record<string, any>>({})
  const [expData, setExpData] = React.useState<any>(null)
  const [expDetail, setExpDetail] = React.useState<any>(null)

  React.useEffect(() => {
    if (catalog) setExpCfg(initParams(catalog.experiment_params))
  }, [catalog])

  React.useEffect(() => {
    api.experimentsList().then(setExpData).catch(() => {})
  }, [])

  return (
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
  )
}
