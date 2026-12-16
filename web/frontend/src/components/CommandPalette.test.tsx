import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor, fireEvent } from "@testing-library/react"
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom"
import { CommandPalette } from "./CommandPalette"
import { api } from "@/lib/api"

vi.mock("@/lib/api", () => ({
  api: { catalog: vi.fn() },
}))

function LocationProbe() {
  const loc = useLocation()
  return <div data-testid="loc">{loc.pathname}|{JSON.stringify(loc.state)}</div>
}

const catalog = {
  operators: [{ name: "TsMean", arity: 2, kind: "rolling", desc: "滚动均值", enabled: true }],
  features: [{ name: "$close", key: "close", desc: "收盘价" }],
  expression_presets: [{ name: "动量", expr: "Sub(Div($close,Ref($close,20)),1)" }],
}

describe("CommandPalette 命令面板", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    ;(api.catalog as any).mockResolvedValue(catalog)
  })

  it("可搜索页面并跳转", async () => {
    const onOpenChange = vi.fn()
    render(
      <MemoryRouter initialEntries={["/"]}>
        <Routes>
          <Route path="/" element={<CommandPalette open onOpenChange={onOpenChange} />} />
          <Route path="/backtest" element={<LocationProbe />} />
        </Routes>
      </MemoryRouter>
    )
    const input = await screen.findByLabelText("搜索命令")
    fireEvent.change(input, { target: { value: "回测" } })
    fireEvent.keyDown(input, { key: "Enter" })
    await waitFor(() => expect(screen.getByTestId("loc").textContent).toContain("/backtest"))
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it("算子检索后回车带入表达式实验室", async () => {
    render(
      <MemoryRouter initialEntries={["/"]}>
        <Routes>
          <Route path="/" element={<CommandPalette open onOpenChange={() => {}} />} />
          <Route path="/expression" element={<LocationProbe />} />
        </Routes>
      </MemoryRouter>
    )
    const input = await screen.findByLabelText("搜索命令")
    await waitFor(() => expect(api.catalog).toHaveBeenCalled())
    fireEvent.change(input, { target: { value: "TsMean" } })
    fireEvent.keyDown(input, { key: "Enter" })
    await waitFor(() => {
      const text = screen.getByTestId("loc").textContent || ""
      expect(text).toContain("/expression")
      expect(text).toContain('"append":"TsMean"')
    })
  })

  it("无匹配时展示空态", async () => {
    render(
      <MemoryRouter initialEntries={["/"]}>
        <CommandPalette open onOpenChange={() => {}} />
      </MemoryRouter>
    )
    const input = await screen.findByLabelText("搜索命令")
    fireEvent.change(input, { target: { value: "不存在的命令xyz" } })
    expect(screen.getByText(/没有匹配/)).toBeInTheDocument()
  })
})
