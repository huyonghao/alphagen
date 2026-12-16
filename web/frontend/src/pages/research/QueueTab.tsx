import * as React from "react"
import { RefreshCw, Play } from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table"
import { api } from "@/lib/api"
import { initParams, ParamsGrid } from "@/components/ParamControls"
import { type TabBaseProps } from "./shared"

type Props = TabBaseProps & {
  returnsText: string
  robustCfg: Record<string, any>
}

export function QueueTab({ catalog, run, returnsText, robustCfg }: Props) {
  const [queueCfg, setQueueCfg] = React.useState<Record<string, any>>({})
  const [queue, setQueue] = React.useState<any>(null)
  const [jobDetail, setJobDetail] = React.useState<any>(null)

  React.useEffect(() => {
    if (catalog) setQueueCfg(initParams(catalog.queue_params))
  }, [catalog])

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
    loadQueue().catch(() => {})
    // 仅在挂载时初始化一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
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
              if (!returnsText.trim()) {
                throw new Error("请先在「稳健性检验」标签填入真实收益数据（一维序列或 [T,N] 矩阵）")
              }
              payload = {
                returns: JSON.parse(returnsText),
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
  )
}
