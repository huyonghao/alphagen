import * as React from "react"
import { Settings2, Cpu, Package, RotateCcw, ExternalLink, FileText, Check, X, Save, Loader2 } from "lucide-react"
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Input } from "@/components/ui/input"
import { Separator } from "@/components/ui/separator"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs"
import { api, getApiKey, setApiKey, type Catalog, type GlobalConfigItem } from "@/lib/api"
import { JsonBlock } from "@/components/ParamControls"
import { ConfirmDialog } from "@/components/ConfirmDialog"
import { toast } from "@/components/Toast"

export default function Settings() {
  const [status, setStatus] = React.useState<any>(null)
  const [catalog, setCatalog] = React.useState<Catalog | null>(null)
  const [schema, setSchema] = React.useState<Record<string, GlobalConfigItem>>({})
  const [draft, setDraft] = React.useState<Record<string, any>>({})
  const [listText, setListText] = React.useState<Record<string, string>>({})
  const [saving, setSaving] = React.useState(false)
  const [baseline, setBaseline] = React.useState("")
  const [confirmReset, setConfirmReset] = React.useState(false)
  const [loadError, setLoadError] = React.useState("")
  const [apiKey, setApiKeyState] = React.useState(() => getApiKey())

  const snapshot = React.useCallback(
    (d: Record<string, any>, t: Record<string, string>) => JSON.stringify([d, t]),
    []
  )

  const load = React.useCallback(() => {
    setLoadError("")
    api.systemStatus().then(setStatus).catch((e) => setLoadError(e?.message || "系统状态加载失败"))
    api.catalog().then(setCatalog).catch(() => {})
    api.getConfig().then((d) => {
      const cfg = d.config || {}
      const texts: Record<string, string> = {}
      Object.entries(cfg).forEach(([k, v]: any) => {
        if (Array.isArray(v)) texts[k] = v.join(", ")
      })
      setSchema(d.schema || {})
      setDraft(cfg)
      setListText(texts)
      setBaseline(snapshot(cfg, texts))
    }).catch((e) => setLoadError(e?.message || "配置加载失败"))
  }, [snapshot])

  React.useEffect(() => { load() }, [load])

  const dirty = baseline !== "" && baseline !== snapshot(draft, listText)

  const discard = () => {
    try {
      const [savedDraft, savedTexts] = JSON.parse(baseline)
      setDraft(savedDraft || {})
      setListText(savedTexts || {})
      toast.info("已撤销未保存的修改")
    } catch { /* ignore */ }
  }

  // 有未保存修改时，刷新/关闭页面前提示
  React.useEffect(() => {
    if (!dirty) return
    const handler = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = "" }
    window.addEventListener("beforeunload", handler)
    return () => window.removeEventListener("beforeunload", handler)
  }, [dirty])

  const save = React.useCallback(async () => {
    if (saving) return
    setSaving(true)
    try {
      // 把列表文本解析回数组；数字字段在前端先做非空/有限值/范围校验，避免发送 null/NaN
      const payload: Record<string, any> = { ...draft }
      for (const [k, item] of Object.entries(schema)) {
        if (["int_list", "float_list", "str_list"].includes(item.type)) {
          const parts = (listText[k] || "").split(",").map((s) => s.trim()).filter(Boolean)
          if (item.type === "int_list" || item.type === "float_list") {
            const nums = parts.map(Number)
            if (nums.some((n) => !Number.isFinite(n)) || (item.type === "int_list" && nums.some((n) => !Number.isInteger(n)))) {
              toast.error("保存失败", `${k} 需填写以逗号分隔的数字`)
              return
            }
            payload[k] = nums
          } else {
            payload[k] = parts
          }
        } else if (item.type === "int" || item.type === "float") {
          const raw = payload[k]
          if (raw === "" || raw === null || raw === undefined) {
            toast.error("保存失败", `${k} 不能为空，请填写有效数字`)
            return
          }
          const num = typeof raw === "number" ? raw : Number(raw)
          if (!Number.isFinite(num)) {
            toast.error("保存失败", `${k} 需为有效数字`)
            return
          }
          if (item.type === "int" && !Number.isInteger(num)) {
            toast.error("保存失败", `${k} 需为整数`)
            return
          }
          if (item.min !== undefined && num < item.min) {
            toast.error("保存失败", `${k} 不能小于 ${item.min}`)
            return
          }
          if (item.max !== undefined && num > item.max) {
            toast.error("保存失败", `${k} 不能大于 ${item.max}`)
            return
          }
          payload[k] = num
        }
      }
      await api.setConfig(payload)
      toast.success("配置已保存", "训练时将自动生效")
      load()
    } catch (e: any) {
      toast.error("保存失败", e.message || String(e))
    } finally {
      setSaving(false)
    }
  }, [saving, draft, listText, schema, load])

  // Ctrl/Cmd+S 保存配置
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault()
        if (dirty) save()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [dirty, save])

  async function reset() {
    setSaving(true)
    try {
      await api.resetConfig()
      setConfirmReset(false)
      toast.success("已恢复默认配置")
      load()
    } catch (e: any) {
      toast.error("重置失败", e.message || String(e))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
    <Tabs defaultValue="config">
      <TabsList>
        <TabsTrigger value="config"><Settings2 className="mr-1.5 h-3.5 w-3.5" />全局配置</TabsTrigger>
        <TabsTrigger value="deps"><Package className="mr-1.5 h-3.5 w-3.5" />依赖状态</TabsTrigger>
        <TabsTrigger value="about"><FileText className="mr-1.5 h-3.5 w-3.5" />关于</TabsTrigger>
      </TabsList>

      <TabsContent value="config" className="mt-4">
        {loadError && (
          <div className="mb-4 flex items-center justify-between gap-2 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-700">
            <span>{loadError}</span>
            <Button size="sm" variant="outline" onClick={load}>重试</Button>
          </div>
        )}
        {dirty && (
          <div className="mb-4 flex items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-800">
            <span>有未保存的修改（Ctrl/⌘+S 可快速保存）</span>
            <Button size="sm" variant="outline" className="h-7 px-2 text-[11px]" onClick={discard}>撤销修改</Button>
          </div>
        )}
        <div className="grid gap-4 md:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="text-base">搜索与生成配置（可编辑）</CardTitle>
              <CardDescription>对应 alphagen/config.py · 保存后训练自动生效，无需改源码</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {Object.entries(schema).filter(([k]) => !k.startsWith("TASK_") && !k.startsWith("GUARD_")).map(([k, item]) => (
                <div key={k} className="space-y-1 rounded-lg border p-3">
                  <div className="flex items-center justify-between gap-2">
                    <p className="font-mono text-xs font-semibold">{k}</p>
                    <Badge variant="outline" className="shrink-0 text-[9px]">{item.type}</Badge>
                  </div>
                  <p className="text-[10px] text-muted-foreground">{item.desc}</p>
                  {["int_list", "float_list", "str_list"].includes(item.type) ? (
                    <Input
                      className="h-8 font-mono text-xs"
                      value={listText[k] ?? ""}
                      onChange={(e) => setListText({ ...listText, [k]: e.target.value })}
                      placeholder="逗号分隔"
                    />
                  ) : (
                    <Input
                      type={item.type === "int" || item.type === "float" ? "number" : "text"}
                      className="h-8 font-mono text-xs"
                      value={draft[k] ?? ""}
                      min={item.min} max={item.max} step={item.step}
                      onChange={(e) => {
                        const raw = e.target.value
                        if (item.type === "int" || item.type === "float") {
                          if (raw.trim() === "") { setDraft({ ...draft, [k]: "" }); return }
                          const n = Number(raw)
                          setDraft({ ...draft, [k]: Number.isFinite(n) ? n : raw })
                        } else {
                          setDraft({ ...draft, [k]: raw })
                        }
                      }}
                    />
                  )}
                </div>
              ))}
              <div className="flex gap-2 pt-1">
                <Button className="flex-1" size="sm" onClick={save} disabled={saving || !dirty}>
                  {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />} 保存配置
                </Button>
                <Button variant="outline" size="sm" onClick={() => setConfirmReset(true)} disabled={saving}>
                  <RotateCcw className="h-4 w-4" /> 恢复默认
                </Button>
              </div>
              <p className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
                <RotateCcw className="h-3 w-3" /> 修改算子集合/时间窗会改变动作空间，需重新训练生效
              </p>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">训练任务资源与保留策略（可编辑）</CardTitle>
              <CardDescription>并发上限、运行时限、日志上限与历史清理；保存后立即对下一次任务生效</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {Object.entries(schema).filter(([k]) => k.startsWith("TASK_")).map(([k, item]) => (
                <div key={k} className="space-y-1 rounded-lg border p-3">
                  <div className="flex items-center justify-between gap-2">
                    <p className="font-mono text-xs font-semibold">{k}</p>
                    <Badge variant="outline" className="shrink-0 text-[9px]">{item.type}</Badge>
                  </div>
                  <p className="text-[10px] text-muted-foreground">{item.desc}</p>
                  <Input
                    type="number"
                    className="h-8 font-mono text-xs"
                    value={draft[k] ?? ""}
                    min={item.min} max={item.max} step={item.step}
                    onChange={(e) => {
                      const raw = e.target.value
                      if (raw.trim() === "") { setDraft({ ...draft, [k]: "" }); return }
                      const n = Number(raw)
                      setDraft({ ...draft, [k]: Number.isFinite(n) ? n : raw })
                    }}
                  />
                </div>
              ))}
              {Object.keys(schema).filter((k) => k.startsWith("TASK_")).length === 0 && (
                <p className="text-xs text-muted-foreground">暂无任务配置项。</p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">资源与安全边界（可编辑）</CardTitle>
              <CardDescription>请求体/表达式上限、存储配额与写操作限流；部署级 ALPHAGEN_* 环境变量可覆盖</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {Object.entries(schema).filter(([k]) => k.startsWith("GUARD_")).map(([k, item]) => (
                <div key={k} className="space-y-1 rounded-lg border p-3">
                  <div className="flex items-center justify-between gap-2">
                    <p className="font-mono text-xs font-semibold">{k}</p>
                    <Badge variant="outline" className="shrink-0 text-[9px]">{item.type}</Badge>
                  </div>
                  <p className="text-[10px] text-muted-foreground">{item.desc}</p>
                  <Input
                    type="number"
                    className="h-8 font-mono text-xs"
                    value={draft[k] ?? ""}
                    min={item.min} max={item.max} step={item.step}
                    onChange={(e) => {
                      const raw = e.target.value
                      if (raw.trim() === "") { setDraft({ ...draft, [k]: "" }); return }
                      const n = Number(raw)
                      setDraft({ ...draft, [k]: Number.isFinite(n) ? n : raw })
                    }}
                  />
                </div>
              ))}
              {Object.keys(schema).filter((k) => k.startsWith("GUARD_")).length === 0 && (
                <p className="text-xs text-muted-foreground">暂无边界配置项。</p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">API 访问密钥（仅当前会话）</CardTitle>
              <CardDescription>后端配置 ALPHAGEN_API_KEY 时，前端请求需携带同一密钥；仅存 sessionStorage，关闭标签页即失效</CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              <Input
                type="password"
                autoComplete="off"
                className="h-8 font-mono text-xs"
                placeholder="未启用鉴权时留空"
                value={apiKey}
                onChange={(e) => {
                  setApiKeyState(e.target.value)
                  setApiKey(e.target.value.trim())
                }}
                aria-label="API 访问密钥"
              />
              <div className="flex items-center justify-between gap-2">
                <p className="text-[10px] text-muted-foreground">
                  {apiKey ? "已设置：后续请求自动携带 X-API-Key 请求头" : "当前未设置（仅本机会话内生效，不会写入后端配置）"}
                </p>
                {apiKey && (
                  <Button size="sm" variant="outline" className="h-7 px-2 text-[11px]" onClick={() => { setApiKeyState(""); setApiKey(""); toast.info("已清除当前会话的 API Key") }}>
                    清除
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">默认算子集合</CardTitle>
              <CardDescription>config.OPERATORS · 已启用的算子（随上方配置更新）</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="flex flex-wrap gap-1.5">
                {catalog?.operators.filter((o) => o.enabled).map((o) => (
                  <Badge key={o.name} variant="secondary" className="font-mono text-[10px]">{o.name}</Badge>
                ))}
              </div>
              <Separator className="my-4" />
              <p className="mb-2 text-xs font-semibold text-muted-foreground">可选但未默认启用</p>
              <div className="flex flex-wrap gap-1.5">
                {catalog?.operators.filter((o) => !o.enabled).map((o) => (
                  <Badge key={o.name} variant="outline" className="font-mono text-[10px] opacity-60">{o.name}</Badge>
                ))}
              </div>
            </CardContent>
          </Card>
        </div>
      </TabsContent>

      <TabsContent value="deps" className="mt-4">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Python 依赖</CardTitle>
            <CardDescription>后端运行环境检测到的重要依赖</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="grid gap-2 md:grid-cols-2">
              {status?.deps && Object.entries(status.deps).map(([name, info]: any) => (
                <div key={name} className="flex items-center justify-between rounded-lg border p-3">
                  <div className="flex items-center gap-2">
                    {info.installed ? <Check className="h-4 w-4 text-emerald-500" /> : <X className="h-4 w-4 text-red-500" />}
                    <span className="font-mono text-xs">{name}</span>
                  </div>
                  <span className="text-[10px] text-muted-foreground">{info.installed ? info.version : "未安装"}</span>
                </div>
              ))}
            </div>
            <Separator className="my-4" />
            <div className="flex items-center gap-2 rounded-lg bg-muted/40 p-3 text-xs">
              <Cpu className="h-4 w-4" />
              <span>计算设备：</span><Badge variant={status?.gpu_available ? "success" : "secondary"}>{status?.device || "检测中"}</Badge>
              <span className="ml-auto text-muted-foreground">Python {status?.python || "—"}</span>
            </div>
            <div className="mt-3 grid gap-2 sm:grid-cols-3 text-xs">
              <div className="rounded-md border p-2"><span className="text-muted-foreground">项目目录：</span><span className="font-mono break-all">{status?.repo_root || "—"}</span></div>
              <div className="rounded-md border p-2"><span className="text-muted-foreground">已保存因子池：</span><span className="font-mono">{status?.stats?.saved_pools ?? "—"}</span></div>
              <div className="rounded-md border p-2"><span className="text-muted-foreground">训练任务记录：</span><span className="font-mono">{status?.stats?.tasks ?? "—"}</span></div>
            </div>
            <JsonBlock value={status} title="系统状态完整输出 JSON" className="mt-3 rounded-md bg-muted/30 p-2" />
          </CardContent>
        </Card>
      </TabsContent>

      <TabsContent value="about" className="mt-4">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">AlphaGen Studio</CardTitle>
            <CardDescription>因子挖掘前后端分离看板</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center gap-2"><ExternalLink className="h-4 w-4" /><span>原项目：</span><a className="text-blue-600 underline" href={catalog?.project.repo} target="_blank" rel="noreferrer">HIT-FinD-Lab/AlphaGen</a></div>
            <div className="flex items-center gap-2"><ExternalLink className="h-4 w-4" /><span>本 Fork：</span><a className="text-blue-600 underline" href={catalog?.project.fork} target="_blank" rel="noreferrer">huyonghao/alphagen</a></div>
            <p className="text-muted-foreground">论文：{catalog?.project.paper}</p>
            <Separator />
            <p className="text-xs leading-relaxed text-muted-foreground">
              前端：React + Vite + Tailwind + shadcn/ui（dashboard-01 风格）<br />
              后端：FastAPI，封装全部后端能力为 REST API<br />
              本看板覆盖后端所有可调选项与功能：3 种挖掘方法（RL / 官方 gplearn GP / LLM）+ 2 类基线（Alpha158+LightGBM / Naive 买入持有）、全部算子/字段、全局配置、PPO 超参、单标的/横截面双口径评价、因子池、回测、数据管理与生成参数。所有参数与变量均可在前端设置并真实生效。挖掘方法产出新因子表达式；基线用于对照，不挖新因子。
            </p>
          </CardContent>
        </Card>
      </TabsContent>
    </Tabs>
    <ConfirmDialog
      open={confirmReset}
      title="恢复默认配置"
      description="所有全局配置（算子集合、常数、训练任务资源与保留策略）都会重置为内置默认值，确定继续？"
      confirmLabel="确认恢复默认"
      destructive
      onCancel={() => setConfirmReset(false)}
      onConfirm={reset}
    />
    </>
  )
}
