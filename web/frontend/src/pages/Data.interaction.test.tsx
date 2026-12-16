import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, fireEvent, waitFor } from "@testing-library/react"
import Data from "./Data"
import { api } from "@/lib/api"

vi.mock("@/lib/api", () => ({
  api: {
    catalog: vi.fn(),
    dataList: vi.fn(),
    dataPreview: vi.fn(),
    uploadData: vi.fn(),
    generateData: vi.fn(),
    validateData: vi.fn(),
    fuyaoSearch: vi.fn(),
    fuyaoFetch: vi.fn(),
  },
}))

describe("Data 页面上传交互", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    ;(api.catalog as any).mockResolvedValue({ data_gen_params: [], fuyao_fetch_params: [], fuyao_search_params: [] })
    ;(api.dataList as any).mockResolvedValue({ items: [] })
    ;(api.uploadData as any).mockResolvedValue({ name: "a.csv", report: { ok: true, usable_modes: ["single"], recommend: "single", rows: 10, columns: ["date"], summary: "ok", single: { usable: true, errors: [], warnings: [], stats: {} }, cross: { usable: false, errors: [], warnings: [], stats: {} } } })
  })

  it("支持拖拽文件上传并刷新列表", async () => {
    render(<Data />)
    await waitFor(() => expect(api.dataList).toHaveBeenCalled())
    const dropZone = screen.getByText(/点击选择文件/).closest("button") as HTMLElement
    const file = new File(["date,close\n2020-01-01,1"], "a.csv", { type: "text/csv" })
    fireEvent.drop(dropZone, { dataTransfer: { files: [file] } })
    await waitFor(() => expect(api.uploadData).toHaveBeenCalledWith(file))
    await waitFor(() => expect(screen.getByText(/导入校验报告/)).toBeInTheDocument())
    expect((api.dataList as any).mock.calls.length).toBeGreaterThanOrEqual(2)
  })
})
