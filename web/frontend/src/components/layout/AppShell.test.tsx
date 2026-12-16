import { describe, it, expect, vi, beforeEach } from "vitest"
import { render, screen, waitFor, fireEvent } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { AppShell } from "./AppShell"
import { api } from "@/lib/api"

vi.mock("@/lib/api", () => ({
  api: { trainList: vi.fn(), catalog: vi.fn() },
}))

const runningTask = { id: "task-1", method_name: "GPU 强化学习", status: "running", progress: 42 }
const failedTask = { id: "task-2", method_name: "遗传规划", status: "failed", progress: 100 }

describe("AppShell 交互", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    ;(api.trainList as any).mockResolvedValue({ items: [runningTask, failedTask] })
    ;(api.catalog as any).mockResolvedValue({ operators: [], features: [], expression_presets: [] })
  })

  it("任务提醒展示运行/失败数量并可展开任务列表", async () => {
    render(<MemoryRouter><AppShell><div>内容</div></AppShell></MemoryRouter>)
    const bell = await screen.findByLabelText("任务提醒（2 条）")
    fireEvent.click(bell)
    expect(screen.getByRole("dialog", { name: "任务提醒" })).toBeInTheDocument()
    expect(screen.getByText("GPU 强化学习")).toBeInTheDocument()
    expect(screen.getByText("42%")).toBeInTheDocument()
  })

  it("Ctrl+K 打开命令面板，Esc 关闭", async () => {
    render(<MemoryRouter><AppShell><div>内容</div></AppShell></MemoryRouter>)
    fireEvent.keyDown(window, { key: "k", ctrlKey: true })
    await waitFor(() => expect(screen.getByLabelText("搜索命令")).toBeInTheDocument())
    fireEvent.keyDown(screen.getByLabelText("搜索命令"), { key: "Escape" })
    await waitFor(() => expect(screen.queryByLabelText("搜索命令")).toBeNull())
  })

  it("帮助按钮打开快捷键说明", async () => {
    render(<MemoryRouter><AppShell><div>内容</div></AppShell></MemoryRouter>)
    fireEvent.click(screen.getByLabelText("快捷键与帮助"))
    expect(screen.getByText("快捷键与操作提示")).toBeInTheDocument()
    expect(screen.getByText(/打开命令面板/)).toBeInTheDocument()
  })

  it("侧边栏折叠状态写入 localStorage", async () => {
    localStorage.clear()
    render(<MemoryRouter><AppShell><div>内容</div></AppShell></MemoryRouter>)
    fireEvent.click(screen.getByLabelText("收起侧边栏"))
    expect(localStorage.getItem("alphagen.sidebar.collapsed")).toBe("1")
    expect(screen.getByLabelText("展开侧边栏")).toBeInTheDocument()
  })
})
