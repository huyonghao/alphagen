import { type ClassValue, clsx } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/** 页面是否处于可见状态；SSR/测试环境无 document 时视为可见，避免轮询被永久暂停。 */
export function isPageVisible(): boolean {
  return typeof document === "undefined" || document.visibilityState !== "hidden"
}

/**
 * A 股涨跌配色约定：涨/正为红、跌/负为绿（与欧美相反）。
 * 全站收益、权重、环比的着色统一走这里，避免各页面各写一套而漂移。
 * - tailwindClass: 用于 className（text-red-600 / text-emerald-600）
 * - hex: 用于图表 Cell/Metric 的 color
 */
export const pnlColorClass = (value: number | null | undefined): string =>
  (value ?? 0) >= 0 ? "text-red-600" : "text-emerald-600"

export const pnlColorHex = (value: number | null | undefined): string =>
  (value ?? 0) >= 0 ? "#dc2626" : "#059669"

/**
 * 时序图的横轴标签：数据用 0 基索引（i/day），展示时转为人类可读的「第 N 个交易日」。
 * 供净值曲线、滚动 IC 曲线等复用，避免 Tooltip 出现裸索引 `i=50`。
 */
export const tradingDayLabel = (value: any): string =>
  `第 ${Number(value) + 1} 个交易日`

/**
 * IC / RankIC 展示精度：固定 4 位小数。IC 是 0.0x 量级，4 位足够且与后端落盘精度对齐，
 * 避免 TableCell/Tooltip 直接渲染浮点长尾（如 0.14319999999999998）。缺失值显示「—」，与全站空值口径一致。
 */
export const formatIC = (value: number | null | undefined): string =>
  typeof value === "number" && Number.isFinite(value) ? value.toFixed(4) : "—"

