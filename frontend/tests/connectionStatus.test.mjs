import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  FAILED_ATTEMPT_THRESHOLD,
  describeConnection,
  resolveDisconnectedStatus,
} from '../src/services/connectionStatus.ts'

test('链路状态判定与文案保持四态唯一来源', async (t) => {
  await t.test('中断后未达到失败阈值时仍按“未连接”处理，达到阈值升级为“连接失败”', () => {
    assert.equal(resolveDisconnectedStatus(0), 'disconnected')
    assert.equal(resolveDisconnectedStatus(1), 'disconnected')
    assert.equal(
      resolveDisconnectedStatus(FAILED_ATTEMPT_THRESHOLD - 1),
      'disconnected',
      '阈值前一次仍应保持可自动恢复的未连接状态',
    )
    assert.equal(resolveDisconnectedStatus(FAILED_ATTEMPT_THRESHOLD), 'failed')
    assert.equal(resolveDisconnectedStatus(FAILED_ATTEMPT_THRESHOLD + 9), 'failed')
  })

  await t.test('已连接：不提供重连按钮', () => {
    const info = describeConnection('connected')
    assert.equal(info.status, 'connected')
    assert.equal(info.label, '已连接')
    assert.equal(info.tone, 'ok')
    assert.equal(info.canReconnect, false, '链路正常时不应出现无效的重连按钮')
    assert.match(info.detail, /实时遥测已连接/)
  })

  await t.test('连接中：只提示进度，不提供重连按钮', () => {
    const first = describeConnection('connecting')
    assert.equal(first.status, 'connecting')
    assert.equal(first.label, '连接中')
    assert.equal(first.tone, 'pending')
    assert.equal(first.canReconnect, false)
    assert.equal(first.detail, '正在连接遥测服务…')

    assert.match(
      describeConnection('connecting', 2).detail,
      /第 2 次重连中/,
      '重连过程应显示当前重连次数',
    )
  })

  await t.test('中断但仍在自动重连：可手动重连', () => {
    const info = describeConnection('disconnected', 1)
    assert.equal(info.label, '未连接')
    assert.equal(info.tone, 'alert')
    assert.equal(info.canReconnect, true)
    assert.match(info.detail, /正在自动重连/)
  })

  await t.test('失败状态或达到阈值：给出可执行的失败说明', () => {
    const failed = describeConnection('failed', FAILED_ATTEMPT_THRESHOLD)
    assert.equal(failed.status, 'failed')
    assert.equal(failed.label, '连接失败')
    assert.equal(failed.tone, 'alert')
    assert.equal(failed.canReconnect, true)
    assert.match(failed.detail, new RegExp(`连续 ${FAILED_ATTEMPT_THRESHOLD} 次`))

    const withBackendError = describeConnection(
      'disconnected',
      4,
      '后端服务不可达（网关 502）',
    )
    assert.equal(withBackendError.label, '连接失败')
    assert.equal(
      withBackendError.detail,
      '后端服务不可达（网关 502）',
      '有后端错误详情时应直接展示，不要把 502 说成 JSON 解析失败',
    )
  })
})
