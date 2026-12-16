import * as React from "react"
import { AlertTriangle, RefreshCw, Home } from "lucide-react"
import { Button } from "@/components/ui/button"

type State = { error: Error | null }

/**
 * 页面级错误边界：任一页面渲染异常时展示可恢复提示，避免整页白屏。
 */
export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error) {
    // 保留控制台堆栈便于排查
    console.error("页面渲染异常:", error)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="flex flex-col items-center justify-center rounded-xl border border-red-200 bg-red-50/50 px-6 py-16 text-center">
        <div className="flex h-12 w-12 items-center justify-center rounded-full bg-red-100">
          <AlertTriangle className="h-6 w-6 text-red-600" />
        </div>
        <p className="mt-4 text-sm font-semibold">页面渲染出错</p>
        <p className="mt-1 max-w-md break-all text-xs text-muted-foreground">{this.state.error.message || String(this.state.error)}</p>
        <div className="mt-4 flex gap-2">
          <Button size="sm" onClick={() => window.location.reload()}>
            <RefreshCw className="mr-1 h-3.5 w-3.5" /> 刷新页面
          </Button>
          <Button size="sm" variant="outline" onClick={() => { window.location.href = "/" }}>
            <Home className="mr-1 h-3.5 w-3.5" /> 返回总览
          </Button>
        </div>
      </div>
    )
  }
}
