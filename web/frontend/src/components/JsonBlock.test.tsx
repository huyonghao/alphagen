import { describe, it, expect, vi, afterEach } from "vitest"
import { render, screen, fireEvent } from "@testing-library/react"
import { JsonBlock } from "./ParamControls"

afterEach(() => vi.unstubAllGlobals())

describe("JsonBlock 完整输出", () => {
  it("展示 JSON 并支持一键复制", () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } })
    render(<JsonBlock value={{ ic: 0.12, note: "ok" }} title="结果 JSON" />)
    expect(screen.getByText("结果 JSON")).toBeInTheDocument()
    fireEvent.click(screen.getByLabelText("复制 结果 JSON"))
    expect(writeText).toHaveBeenCalledWith(JSON.stringify({ ic: 0.12, note: "ok" }, null, 2))
  })

  it("空值不渲染", () => {
    const { container } = render(<JsonBlock value={null} />)
    expect(container.firstChild).toBeNull()
  })
})
