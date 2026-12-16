import * as React from "react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { api } from "@/lib/api"
import { initParams, ParamsGrid, JsonBlock } from "@/components/ParamControls"
import type { TabBaseProps } from "./shared"

export function GovTab({ catalog, run }: TabBaseProps) {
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

  React.useEffect(() => {
    if (catalog) setGovCfg(initParams(catalog.governance_params))
  }, [catalog])

  return (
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
  )
}
