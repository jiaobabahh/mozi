type CommandKind = 'avoidance' | 'cooperation' | 'tender' | 'airGround' | 'natural' | 'wind'

interface Command<T> {
  start: () => void
  request: () => Promise<T>
  success: (result: T) => void
  failure: (message: string) => void
  finish: () => void
}

/**
 * 切换回放时服务器可能已经执行了 POST，不重试，也不把迟到的结果写回新视图。
 * 同类操作在请求结束前互斥。避障允许改选目标，只展示最近所选机体的结果。
 */
export function createLiveCommands(onBlocked: () => void) {
  const pending = new Map<string, number>()
  let selectedAvoidance: string | undefined
  let replaying = false
  let revision = 0

  function setReplay(next: boolean) {
    if (next && !replaying) revision++
    replaying = next
  }

  async function run<T>(kind: CommandKind, command: Command<T>, target?: string) {
    if (replaying) {
      onBlocked()
      return
    }
    const key = kind === 'avoidance' ? `avoidance:${target}` : kind
    const previous = pending.get(key)
    if (previous !== undefined) {
      // A → B → A can reselect the first in-flight plan without sending another POST.
      if (kind === 'avoidance' && previous === revision && selectedAvoidance !== key) {
        selectedAvoidance = key
        command.start()
      }
      return
    }
    const startedAt = revision
    pending.set(key, startedAt)
    if (kind === 'avoidance') selectedAvoidance = key
    const selected = () => kind !== 'avoidance' || selectedAvoidance === key
    const isCurrent = () => selected() && startedAt === revision
    try {
      command.start()
      const result = await command.request()
      if (isCurrent()) command.success(result)
    } catch (error) {
      if (isCurrent()) command.failure(error instanceof Error ? error.message : '未知错误')
    } finally {
      pending.delete(key)
      if (selected()) command.finish()
    }
  }

  return { run, setReplay }
}
