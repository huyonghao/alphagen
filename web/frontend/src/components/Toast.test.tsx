import { describe, it, expect } from "vitest"
import { render, screen, fireEvent, act } from "@testing-library/react"
import { ToastViewport, toast } from "./Toast"

describe("Toast 全局提示", () => {
  it("成功提示渲染标题与描述，并可手动关闭", () => {
    render(<ToastViewport />)
    act(() => { toast.success("保存成功", "已写入运行配置") })
    expect(screen.getByText("保存成功")).toBeInTheDocument()
    expect(screen.getByText("已写入运行配置")).toBeInTheDocument()
    fireEvent.click(screen.getByLabelText("关闭提示"))
    expect(screen.queryByText("保存成功")).toBeNull()
  })

  it("错误提示使用 alert 语义", () => {
    render(<ToastViewport />)
    act(() => { toast.error("启动失败") })
    const alert = screen.getByRole("alert")
    expect(alert.textContent).toContain("启动失败")
  })
})
