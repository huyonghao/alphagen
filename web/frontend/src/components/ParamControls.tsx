import * as React from "react"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { Slider } from "@/components/ui/slider"
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select"
import type { ParamDef } from "@/lib/api"
import { Check, Copy } from "lucide-react"
import { toast } from "@/components/Toast"

/** 把 catalog 参数列表初始化为默认值表单。 */
export function initParams(list: ParamDef[] | undefined): Record<string, any> {
  const out: Record<string, any> = {}
  ;(list || []).forEach((p) => { out[p.key] = p.default })
  return out
}

type ParamControlProps = {
  param: ParamDef
  value: any
  onChange: (v: any) => void
  files?: string[]
}

/**
 * 通用参数控件：由 catalog 动态渲染，支持 bool/select/int/float/str/datafile。
 * 页面不再硬编码参数控件与默认值，后端新增参数即可自动出现在前端。
 */
export function ParamControl({ param, value, onChange, files = [] }: ParamControlProps) {
  const id = React.useId()
  if (param.type === "bool") {
    return (
      <div>
        <Label htmlFor={id} className="text-[11px]" title={param.desc}>{param.label}</Label>
        <div className="mt-1 flex items-center gap-2">
          <Switch id={id} checked={Boolean(value)} onCheckedChange={onChange} />
          <span className="text-[11px] text-muted-foreground">{value ? "开启" : "关闭"}</span>
        </div>
      </div>
    )
  }
  if (param.type === "select") {
    return (
      <div>
        <Label htmlFor={id} className="text-[11px]" title={param.desc}>{param.label}</Label>
        <select
          id={id}
          className="mt-1 block h-8 w-full rounded-md border bg-background px-2 text-xs"
          value={String(value ?? param.default ?? "")}
          onChange={(e) => onChange(e.target.value)}
        >
          {(param.options || []).map((o) => (
            <option key={o} value={o}>{param.option_labels?.[o] ?? o}</option>
          ))}
        </select>
      </div>
    )
  }
  if (param.type === "datafile") {
    return (
      <div>
        <Label htmlFor={id} className="text-[11px]" title={param.desc}>{param.label}</Label>
        <div className="mt-1 space-y-1">
          <Input
            id={id}
            className="h-8 text-xs font-mono"
            placeholder="选择或输入数据文件路径"
            value={value || ""}
            onChange={(e) => onChange(e.target.value)}
          />
          {files.length > 0 && (
            <Select value={value || undefined} onValueChange={onChange}>
              <SelectTrigger className="h-8 text-xs"><SelectValue placeholder="从已上传数据中选择…" /></SelectTrigger>
              <SelectContent>
                {files.map((f) => <SelectItem key={f} value={f} className="text-xs font-mono">{f}</SelectItem>)}
              </SelectContent>
            </Select>
          )}
        </div>
      </div>
    )
  }
  if (param.type === "int" || param.type === "float") {
    const isStep = param.min !== undefined && param.max !== undefined && param.step !== undefined &&
      (param.max - param.min) / param.step <= 20
    if (isStep && param.type === "float") {
      return (
        <div>
          <Label htmlFor={id} className="text-[11px]" title={param.desc}>{param.label}</Label>
          <div className="mt-1 flex items-center gap-3">
            <Slider
              value={[value ?? param.default]}
              min={param.min} max={param.max} step={param.step}
              onValueChange={([v]) => onChange(v)}
              className="flex-1"
            />
            <span className="w-14 text-right font-mono text-xs">{value ?? param.default}</span>
          </div>
        </div>
      )
    }
    return (
      <div>
        <Label htmlFor={id} className="text-[11px]" title={param.desc}>{param.label}</Label>
        <Input
          id={id}
          className="mt-1 h-8 w-28 text-xs"
          type="number"
          min={param.min}
          max={param.max}
          step={param.type === "int" ? (param.step ?? 1) : (param.step ?? 0.01)}
          value={value === null ? "" : (value ?? param.default ?? 0)}
          onChange={(e) => onChange(
            e.target.value === "" ? (param.nullable ? "" : Number(e.target.value)) : Number(e.target.value)
          )}
        />
      </div>
    )
  }
  return (
    <div>
      <Label htmlFor={id} className="text-[11px]" title={param.desc}>{param.label}</Label>
      <Input
        id={id}
        className="mt-1 h-8 w-40 text-xs font-mono"
        type={param.sensitive ? "password" : "text"}
        value={String(value ?? "")}
        placeholder={param.sensitive ? "留空则使用内置启发式生成器" : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  )
}

/** 参数网格：按 catalog 顺序渲染一组参数。 */
export function ParamsGrid({ params, values, onChange, files }: {
  params: ParamDef[] | undefined
  values: Record<string, any>
  onChange: (next: Record<string, any>) => void
  files?: string[]
}) {
  if (!params || params.length === 0) return null
  return (
    <div className="flex flex-wrap items-end gap-3">
      {params.map((p) => (
        <ParamControl
          key={p.key}
          param={p}
          value={values[p.key]}
          files={files}
          onChange={(v) => onChange({ ...values, [p.key]: v })}
        />
      ))}
    </div>
  )
}

/** 完整输出展示：保证后端返回的每个字段都能被看到。 */
export function JsonBlock({ value, title = "完整输出 JSON", className }: {
  value: any
  title?: string
  className?: string
}) {
  const [copied, setCopied] = React.useState(false)
  if (value == null) return null
  const text = JSON.stringify(value, null, 2)
  const copy = (e: React.MouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    navigator.clipboard?.writeText(text)
    setCopied(true)
    toast.success("已复制 JSON")
    window.setTimeout(() => setCopied(false), 1500)
  }
  return (
    <details className={className ?? "rounded-md bg-muted/30 p-2"}>
      <summary className="flex cursor-pointer items-center justify-between gap-2 text-[11px] text-muted-foreground">
        <span>{title}</span>
        <button
          type="button"
          onClick={copy}
          aria-label={`复制 ${title}`}
          title="复制 JSON"
          className="rounded p-0.5 transition-colors hover:bg-black/5 hover:text-foreground"
        >
          {copied ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
        </button>
      </summary>
      <pre className="mt-1 max-h-72 overflow-auto font-mono text-[11px]">{text}</pre>
    </details>
  )
}
