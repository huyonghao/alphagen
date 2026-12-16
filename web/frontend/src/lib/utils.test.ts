/**
 * A 股涨跌配色工具守护：全站收益/权重/环比统一「涨红跌绿」，
 * 避免各页面内联各写一套而漂移（曾出现 Backtest 正绿负红与全站相反）。
 */
import { describe, it, expect } from "vitest"
import { pnlColorClass, pnlColorHex, isPageVisible, tradingDayLabel, formatIC } from "./utils"

describe("A 股涨红跌绿配色", () => {
  it("class：正收益红、负收益绿", () => {
    expect(pnlColorClass(0.12)).toBe("text-red-600")
    expect(pnlColorClass(-0.08)).toBe("text-emerald-600")
    expect(pnlColorClass(0)).toBe("text-red-600")
  })

  it("hex：正收益红、负收益绿（图表与 Metric 用）", () => {
    expect(pnlColorHex(0.23)).toBe("#dc2626")
    expect(pnlColorHex(-0.16)).toBe("#059669")
    expect(pnlColorHex(0)).toBe("#dc2626")
  })

  it("null/undefined 视为 0（红），不产生 NaN 着色", () => {
    expect(pnlColorClass(null)).toBe("text-red-600")
    expect(pnlColorClass(undefined)).toBe("text-red-600") // undefined ?? 0 → 0 → 红
    expect(pnlColorHex(null)).toBe("#dc2626")
    expect(pnlColorHex(undefined)).toBe("#dc2626")
  })
})

describe("时序图横轴标签", () => {
  it("把 0 基索引转为 1 基的「第 N 个交易日」", () => {
    expect(tradingDayLabel(0)).toBe("第 1 个交易日")
    expect(tradingDayLabel(49)).toBe("第 50 个交易日")
  })
})

describe("IC 展示精度", () => {
  it("截断浮点长尾为 4 位小数", () => {
    expect(formatIC(0.14319999999999998)).toBe("0.1432")
    expect(formatIC(0.13)).toBe("0.1300")
    expect(formatIC(-0.0456)).toBe("-0.0456")
  })

  it("缺失或非数值显示占位符，不渲染 NaN", () => {
    expect(formatIC(null)).toBe("—")
    expect(formatIC(undefined)).toBe("—")
    expect(formatIC(NaN)).toBe("—")
  })
})

describe("页面可见性判断（轮询暂停依据）", () => {
  it("无 document 或可见时返回 true", () => {
    // jsdom 默认 visibilityState 为 "visible"
    expect(isPageVisible()).toBe(true)
  })

  it("页面隐藏时返回 false，轮询应跳过", () => {
    const spy = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden")
    try {
      expect(isPageVisible()).toBe(false)
    } finally {
      spy.mockRestore()
    }
  })
})
