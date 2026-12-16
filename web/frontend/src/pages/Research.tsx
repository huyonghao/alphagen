import * as React from "react"
import { useLocation, useNavigate } from "react-router-dom"
import { ShieldCheck, Database, BookOpen, Cpu, ListChecks, FileText } from "lucide-react"
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs"
import { api, type Catalog } from "@/lib/api"
import { initParams } from "@/components/ParamControls"
import { ConfirmDialog } from "@/components/ConfirmDialog"
import { toast } from "@/components/Toast"
import { usePersistentState } from "@/lib/usePersistentState"
import { RobustnessTab } from "./research/RobustnessTab"
import { ExecTab } from "./research/ExecTab"
import { KnowledgeTab } from "./research/KnowledgeTab"
import { GovTab } from "./research/GovTab"
import { QueueTab } from "./research/QueueTab"
import { ExpTab } from "./research/ExpTab"
import type { ConfirmRequest } from "./research/shared"

export default function Research() {
  const location = useLocation()
  const nav = useNavigate()
  const [catalog, setCatalog] = React.useState<Catalog | null>(null)
  const [tab, setTab] = usePersistentState<string>("research.tab", "robust")
  const [error, setError] = React.useState("")
  // 二次确认：记录待执行的破坏性操作
  const [confirm, setConfirm] = React.useState<ConfirmRequest | null>(null)
  // 稳健性输入与队列共享（队列页提交稳健性任务时复用同一份收益序列与参数）
  const [returnsText, setReturnsText] = React.useState("")
  const [robustCfg, setRobustCfg] = React.useState<Record<string, any>>({})
  // 从表达式实验室收藏表达式时带过来的预填内容
  const [kbPrefill, setKbPrefill] = React.useState<{ name?: string; expression?: string } | null>(null)

  React.useEffect(() => {
    api.catalog().then((c) => {
      setCatalog(c)
      setRobustCfg(initParams(c.robustness_params))
    }).catch(() => {})
  }, [])

  // 支持从表达式实验室收藏表达式：切到知识库并预填表单
  React.useEffect(() => {
    const st = location.state as { kb?: { name?: string; expression?: string } } | null
    if (st?.kb) {
      setTab("kb")
      setKbPrefill(st.kb)
      nav(location.pathname, { replace: true, state: null })
    }
  }, [location.state, location.pathname, nav, setTab])

  const run = React.useCallback(async (fn: () => Promise<void>, successMsg?: string) => {
    setError("")
    try {
      await fn()
      if (successMsg) toast.success(successMsg)
    } catch (e: any) {
      const msg = e.message || String(e)
      setError(msg)
      toast.error("操作失败", msg)
    }
  }, [])

  const askConfirm = React.useCallback((req: ConfirmRequest) => setConfirm(req), [])
  const handlePrefillHandled = React.useCallback(() => setKbPrefill(null), [])

  return (
    <div className="space-y-4">
      {error && (
        <div className="flex items-start justify-between gap-2 rounded-md border border-red-300 bg-red-50 p-2 text-xs text-red-700">
          <span>{error}</span>
          <button onClick={() => setError("")} className="shrink-0 rounded px-1 hover:bg-red-100" aria-label="关闭错误提示">×</button>
        </div>
      )}
      <ConfirmDialog
        open={Boolean(confirm)}
        title={confirm?.title || ""}
        description={confirm?.description}
        confirmLabel={confirm?.confirmLabel}
        destructive
        onCancel={() => setConfirm(null)}
        onConfirm={async () => {
          if (!confirm) return
          try {
            await confirm.onConfirm()
            setConfirm(null)
          } catch (e: any) {
            const msg = e.message || String(e)
            setError(msg)
            toast.error("操作失败", msg)
          }
        }}
      />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="flex-wrap">
          <TabsTrigger value="robust"><ShieldCheck className="mr-1 h-4 w-4" />稳健性检验</TabsTrigger>
          <TabsTrigger value="exec"><Cpu className="mr-1 h-4 w-4" />市场与撮合</TabsTrigger>
          <TabsTrigger value="kb"><BookOpen className="mr-1 h-4 w-4" />因子知识库</TabsTrigger>
          <TabsTrigger value="gov"><Database className="mr-1 h-4 w-4" />数据治理</TabsTrigger>
          <TabsTrigger value="queue"><ListChecks className="mr-1 h-4 w-4" />异步队列</TabsTrigger>
          <TabsTrigger value="exp"><FileText className="mr-1 h-4 w-4" />实验追踪</TabsTrigger>
        </TabsList>

        <TabsContent value="robust">
          <RobustnessTab
            catalog={catalog}
            run={run}
            askConfirm={askConfirm}
            returnsText={returnsText}
            setReturnsText={setReturnsText}
            robustCfg={robustCfg}
            setRobustCfg={setRobustCfg}
          />
        </TabsContent>
        <TabsContent value="exec">
          <ExecTab catalog={catalog} run={run} askConfirm={askConfirm} />
        </TabsContent>
        <TabsContent value="kb">
          <KnowledgeTab
            catalog={catalog}
            run={run}
            askConfirm={askConfirm}
            prefill={kbPrefill}
            onPrefillHandled={handlePrefillHandled}
          />
        </TabsContent>
        <TabsContent value="gov">
          <GovTab catalog={catalog} run={run} askConfirm={askConfirm} />
        </TabsContent>
        <TabsContent value="queue">
          <QueueTab catalog={catalog} run={run} askConfirm={askConfirm} returnsText={returnsText} robustCfg={robustCfg} />
        </TabsContent>
        <TabsContent value="exp">
          <ExpTab catalog={catalog} run={run} askConfirm={askConfirm} />
        </TabsContent>
      </Tabs>
    </div>
  )
}
