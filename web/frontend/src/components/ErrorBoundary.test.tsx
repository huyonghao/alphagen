import * as React from "react"
import { describe, it, expect, vi } from "vitest"
import { render, screen, fireEvent } from "@testing-library/react"
import { ErrorBoundary } from "./ErrorBoundary"

function Boom(): React.ReactElement {
  throw new Error("渲染失败测试")
}

describe("ErrorBoundary 页面级容错", () => {
  it("子组件抛错时显示可恢复提示与操作按钮", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {})
    render(<ErrorBoundary><Boom /></ErrorBoundary>)
    expect(screen.getByText("页面渲染出错")).toBeInTheDocument()
    expect(screen.getByText("渲染失败测试")).toBeInTheDocument()
    expect(screen.getByText("刷新页面")).toBeInTheDocument()
    expect(screen.getByText("返回总览")).toBeInTheDocument()
    spy.mockRestore()
  })

  it("正常渲染子节点", () => {
    render(<ErrorBoundary><div>正常内容</div></ErrorBoundary>)
    expect(screen.getByText("正常内容")).toBeInTheDocument()
  })
})
