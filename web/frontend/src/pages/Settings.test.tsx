import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor, fireEvent } from "@testing-library/react"
import Settings from "./Settings"
import { api } from "@/lib/api"

const mockSetApiKey = vi.fn()
const mockGetApiKey = vi.fn(() => "")
vi.mock("@/lib/api", () => ({
  api: {
    systemStatus: vi.fn(),
    catalog: vi.fn(),
    getConfig: vi.fn(),
    setConfig: vi.fn(),
    resetConfig: vi.fn(),
  },
  getApiKey: () => mockGetApiKey(),
  setApiKey: (...args: any[]) => mockSetApiKey(...args),
}))

describe("Settings 页面", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    ;(api.systemStatus as any).mockResolvedValue({ deps: {}, device: "CPU", python: "3.15.2", stats: { saved_pools: 2, tasks: 1 }, repo_root: "/repo" })
    ;(api.catalog as any).mockResolvedValue({ operators: [], project: { repo: "r", fork: "f", paper: "p" } })
    ;(api.getConfig as any).mockResolvedValue({
      schema: {
        MAX_EXPR_LENGTH: { type: "int", default: 15, value: 15, desc: "表达式长度" },
        TASK_MAX_CONCURRENT: { type: "int", default: 1, value: 1, desc: "并发上限" },
        TASK_TIMEOUT_SECONDS: { type: "int", default: 21600, value: 21600, desc: "运行时限" },
      },
      config: { MAX_EXPR_LENGTH: 15, TASK_MAX_CONCURRENT: 1, TASK_TIMEOUT_SECONDS: 21600 },
    })
    ;(api.setConfig as any).mockResolvedValue({ ok: true })
    ;(api.resetConfig as any).mockResolvedValue({ ok: true })
  })

  it("分组展示搜索配置与任务资源配置并保存全部字段", async () => {
    render(<Settings />)
    await waitFor(() => expect(screen.getByText("训练任务资源与保留策略（可编辑）")).toBeInTheDocument())
    expect(screen.getByText("TASK_MAX_CONCURRENT")).toBeInTheDocument()
    expect(screen.getByText("TASK_TIMEOUT_SECONDS")).toBeInTheDocument()
    const row = screen.getByText("TASK_MAX_CONCURRENT").closest("div")!.parentElement!
    const input = row.querySelector("input") as HTMLInputElement
    fireEvent.change(input, { target: { value: "4" } })
    fireEvent.click(screen.getByText("保存配置"))
    await waitFor(() => expect(api.setConfig).toHaveBeenCalledWith(expect.objectContaining({
      TASK_MAX_CONCURRENT: 4, TASK_TIMEOUT_SECONDS: 21600, MAX_EXPR_LENGTH: 15,
    })))
  })

  it("未修改时禁用保存，修改后提示未保存，重置需二次确认", async () => {
    render(<Settings />)
    await waitFor(() => expect(screen.getByText("TASK_MAX_CONCURRENT")).toBeInTheDocument())
    const saveBtn = screen.getByText("保存配置").closest("button") as HTMLButtonElement
    expect(saveBtn.disabled).toBe(true)
    const row = screen.getByText("MAX_EXPR_LENGTH").closest("div")!.parentElement!
    fireEvent.change(row.querySelector("input") as HTMLInputElement, { target: { value: "16" } })
    expect(screen.getByText(/有未保存的修改/)).toBeInTheDocument()
    expect(saveBtn.disabled).toBe(false)
    fireEvent.click(screen.getByText("恢复默认"))
    expect(screen.getByText("恢复默认配置")).toBeInTheDocument()
    expect(api.resetConfig).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText("确认恢复默认"))
    await waitFor(() => expect(api.resetConfig).toHaveBeenCalled())
  })

  it("API 访问密钥仅写入当前会话并支持清除", async () => {
    render(<Settings />)
    await waitFor(() => expect(screen.getByText("API 访问密钥（仅当前会话）")).toBeInTheDocument())
    const input = screen.getByLabelText("API 访问密钥") as HTMLInputElement
    fireEvent.change(input, { target: { value: " secret-key " } })
    expect(mockSetApiKey).toHaveBeenCalledWith("secret-key")
    expect(screen.getByText(/后续请求自动携带 X-API-Key/)).toBeInTheDocument()
    fireEvent.click(screen.getByText("清除"))
    expect(mockSetApiKey).toHaveBeenCalledWith("")
  })

  it("数字字段清空后保存被拦截，不发送无效请求", async () => {
    render(<Settings />)
    await waitFor(() => expect(screen.getByText("TASK_MAX_CONCURRENT")).toBeInTheDocument())
    const row = screen.getByText("TASK_MAX_CONCURRENT").closest("div")!.parentElement!
    const input = row.querySelector("input") as HTMLInputElement
    fireEvent.change(input, { target: { value: "" } })
    expect(input.value).toBe("")
    fireEvent.click(screen.getByText("保存配置"))
    await waitFor(() => expect((screen.getByText("保存配置").closest("button") as HTMLButtonElement).disabled).toBe(false))
    expect(api.setConfig).not.toHaveBeenCalled()
  })

  it("超出 schema 范围的数字在保存前被拦截", async () => {
    ;(api.getConfig as any).mockResolvedValue({
      schema: {
        MAX_EXPR_LENGTH: { type: "int", default: 15, value: 15, desc: "表达式长度", min: 1, max: 100 },
      },
      config: { MAX_EXPR_LENGTH: 15 },
    })
    render(<Settings />)
    await waitFor(() => expect(screen.getByText("MAX_EXPR_LENGTH")).toBeInTheDocument())
    const row = screen.getByText("MAX_EXPR_LENGTH").closest("div")!.parentElement!
    fireEvent.change(row.querySelector("input") as HTMLInputElement, { target: { value: "999" } })
    fireEvent.click(screen.getByText("保存配置"))
    await waitFor(() => expect((screen.getByText("保存配置").closest("button") as HTMLButtonElement).disabled).toBe(false))
    expect(api.setConfig).not.toHaveBeenCalled()
  })

  it("可撤销未保存的修改并恢复输入值", async () => {
    render(<Settings />)
    await waitFor(() => expect(screen.getByText("MAX_EXPR_LENGTH")).toBeInTheDocument())
    const row = screen.getByText("MAX_EXPR_LENGTH").closest("div")!.parentElement!
    const input = row.querySelector("input") as HTMLInputElement
    fireEvent.change(input, { target: { value: "20" } })
    expect(screen.getByText(/有未保存的修改/)).toBeInTheDocument()
    fireEvent.click(screen.getByText("撤销修改"))
    expect(screen.queryByText(/有未保存的修改/)).toBeNull()
    expect((screen.getByText("MAX_EXPR_LENGTH").closest("div")!.parentElement!.querySelector("input") as HTMLInputElement).value).toBe("15")
  })
})
