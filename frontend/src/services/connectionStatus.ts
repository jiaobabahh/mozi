import type { TelemetryConnectionStatus } from '../types'

// 全站唯一的链路状态文案来源：顶栏、底部状态条、地图状态面板都从这里取词，
// 避免同一个 WebSocket 出现“后端未连接 / 待连接 / 系统连接待确认”等多种说法。
//
// 四种状态与 telemetryStore 的实际行为一一对应：
//   connecting   正在建立连接（含退避等待中的重连）
//   connected    已收到实时帧
//   disconnected 连接中断但失败次数还没到阈值，仍处于自动重连
//   failed       连续失败达到阈值，需要人工确认后端后手动重连

/** 连续失败多少次后把链路判定为“连接失败”。 */
export const FAILED_ATTEMPT_THRESHOLD = 3

export interface TelemetryConnectionInfo {
  status: TelemetryConnectionStatus
  retryAttempt: number
  lastError: string | null
}

export interface ConnectionDescriptor {
  /** 原始链路状态，供调用方做分支判断，避免比对中文标签。 */
  status: TelemetryConnectionStatus
  /** 状态主标签，固定四选一。 */
  label: '未连接' | '连接中' | '已连接' | '连接失败'
  /** 一行补充说明，直接展示给运行人员。 */
  detail: string
  tone: 'ok' | 'pending' | 'alert'
  /** 只有链路不可用时才显示“重连”按钮，避免无效按钮。 */
  canReconnect: boolean
}

export function resolveDisconnectedStatus(attempt: number): TelemetryConnectionStatus {
  return attempt >= FAILED_ATTEMPT_THRESHOLD ? 'failed' : 'disconnected'
}

export function describeConnection(
  status: TelemetryConnectionStatus,
  retryAttempt = 0,
  lastError: string | null = null,
): ConnectionDescriptor {
  if (status === 'connected') {
    return {
      status,
      label: '已连接',
      detail: '实时遥测已连接 · 5 帧/秒',
      tone: 'ok',
      canReconnect: false,
    }
  }

  if (status === 'connecting') {
    return {
      status,
      label: '连接中',
      detail: retryAttempt > 0 ? `第 ${retryAttempt} 次重连中…` : '正在连接遥测服务…',
      tone: 'pending',
      canReconnect: false,
    }
  }

  if (status === 'failed' || retryAttempt >= FAILED_ATTEMPT_THRESHOLD) {
    return {
      status,
      label: '连接失败',
      detail: lastError ?? `连续 ${retryAttempt} 次重连仍未成功，请检查后端服务`,
      tone: 'alert',
      canReconnect: true,
    }
  }

  return {
    status,
    label: '未连接',
    detail: '遥测连接已中断，正在自动重连…',
    tone: 'alert',
    canReconnect: true,
  }
}
