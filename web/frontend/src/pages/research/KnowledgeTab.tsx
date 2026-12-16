import * as React from "react"
import { RefreshCw, Download, Search, Trash2 } from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Badge } from "@/components/ui/badge"
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from "@/components/ui/table"
import { api } from "@/lib/api"
import { initParams } from "@/components/ParamControls"
import { toast } from "@/components/Toast"
import type { TabBaseProps } from "./shared"

type Props = TabBaseProps & {
  prefill: { name?: string; expression?: string } | null
  onPrefillHandled: () => void
}

export function KnowledgeTab({ catalog, run, askConfirm, prefill, onPrefillHandled }: Props) {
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

  React.useEffect(() => {
    if (!catalog) return
    setKbCfg(initParams(catalog.knowledge_params))
    const defaultSource = (catalog.knowledge_params || []).find((p) => p.key === "source")?.default
    const firstCategory = catalog.knowledge_categories?.[0]?.key
    setKbForm((f) => ({
      ...f,
      source: defaultSource ? String(defaultSource) : f.source,
      category: firstCategory && !catalog.knowledge_categories.some((x) => x.key === f.category)
        ? firstCategory
        : f.category,
    }))
  }, [catalog])

  React.useEffect(() => {
    if (!prefill) return
    setKbForm((f) => ({
      ...f,
      name: prefill.name ?? f.name,
      expression: prefill.expression ?? f.expression,
    }))
    onPrefillHandled()
  }, [prefill, onPrefillHandled])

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

  React.useEffect(() => {
    loadKnowledge().catch(() => {})
    // 仅在挂载时初始化一次
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const searchKnowledge = () => run(async () => {
    const d = await api.knowledgeSearch({ query: kbQuery, category: kbCategory || undefined, tag: kbTag || undefined, limit: kbCfg.limit })
    setKbItems(d.items || [])
  }, "搜索完成")

  const submitKnowledge = async () => {
    if (!kbForm.name.trim() || !kbForm.expression.trim()) {
      throw new Error("请填写因子名称与表达式")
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
                        <Button variant="ghost" size="icon" aria-label={`删除因子 ${item.name}`} onClick={() => askConfirm({
                          title: "删除知识库条目",
                          description: `确定删除「${item.name}」？该操作不可撤销。`,
                          confirmLabel: "删除",
                          onConfirm: async () => {
                            await api.knowledgeDelete(item.id)
                            await loadKnowledge()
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
  )
}
