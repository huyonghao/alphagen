import * as React from "react"
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom"
import { Loader2 } from "lucide-react"
import { AppShell } from "@/components/layout/AppShell"
import { ErrorBoundary } from "@/components/ErrorBoundary"

// 路由级懒加载：首屏只加载当前页，降低初始包体与等待时间
const Overview = React.lazy(() => import("@/pages/Overview"))
const Mining = React.lazy(() => import("@/pages/Mining"))
const Expression = React.lazy(() => import("@/pages/Expression"))
const Pool = React.lazy(() => import("@/pages/Pool"))
const Data = React.lazy(() => import("@/pages/Data"))
const Backtest = React.lazy(() => import("@/pages/Backtest"))
const Compare = React.lazy(() => import("@/pages/Compare"))
const Settings = React.lazy(() => import("@/pages/Settings"))
const Research = React.lazy(() => import("@/pages/Research"))

function PageLoading() {
  return (
    <div className="flex items-center justify-center gap-2 py-24 text-sm text-muted-foreground" role="status">
      <Loader2 className="h-4 w-4 animate-spin" /> 页面加载中…
    </div>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AppShell>
        <ErrorBoundary>
        <React.Suspense fallback={<PageLoading />}>
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/mining" element={<Mining />} />
            <Route path="/expression" element={<Expression />} />
            <Route path="/pool" element={<Pool />} />
            <Route path="/data" element={<Data />} />
            <Route path="/backtest" element={<Backtest />} />
            <Route path="/compare" element={<Compare />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/research" element={<Research />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </React.Suspense>
        </ErrorBoundary>
      </AppShell>
    </BrowserRouter>
  )
}
