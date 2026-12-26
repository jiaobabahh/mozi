import { WorkspaceDialog } from './WorkspaceDialog'
import { BrainCircuit, Send, X } from 'lucide-react'
import type { AIIntentDispatchResult } from '../types'

interface Props {
  aiCommand: string
  setAiCommand: (command: string) => void
  aiDispatchResult: AIIntentDispatchResult | null
  aiCommandError: string | null
  isAIProcessing: boolean
  windNotice: { message: string; isError: boolean } | null
  onClose: () => void
  onDispatch: (command: string) => void
}

export function NaturalDispatchDialog({
  aiCommand, setAiCommand, aiDispatchResult, aiCommandError, isAIProcessing, windNotice, onClose, onDispatch,
}: Props) {
  return (
    <WorkspaceDialog kind="intent" onClose={onClose}>
      <div className="ai-command-heading">
        <span id="ai-command-title"><BrainCircuit size={14} /> SkyMind AI · 离线意图解析</span>
        <div>
          <span className="ai-local-badge">本地规则 · 无外部 LLM</span>
          <button
            className="ai-command-close"
            type="button"
            aria-label="关闭 AI 意图派单"
            onClick={onClose}
          >
            <X size={14} />
          </button>
        </div>
      </div>
      <form className="ai-command-form" onSubmit={event => {
        event.preventDefault()
        onDispatch(aiCommand)
      }}>
        <input
          aria-label="自然语言任务指令"
          value={aiCommand}
          onChange={(event) => setAiCommand(event.target.value)}
          placeholder="例如：南山高新园区急需除颤仪，调派复合翼长续航机型前往"
          maxLength={500}
        />
        <button type="submit" disabled={isAIProcessing || aiCommand.trim().length < 4}>
          <Send size={13} />
          {isAIProcessing ? '解析中…' : '解析并派单'}
        </button>
      </form>
      <div className="ai-command-presets">
        <button
          type="button"
          onClick={() => setAiCommand('南山高新园区急需除颤仪，调派复合翼长续航机型前往')}
        >
          南山急送除颤仪
        </button>
        <button
          type="button"
          onClick={() => setAiCommand('盐田港口急需医疗物资，请派重载机型')}
        >
          盐田港区重载急件
        </button>
      </div>
      {aiCommandError && <p className="ai-command-feedback is-error" role="alert">{aiCommandError}</p>}
      {windNotice && (
        <p className={`ai-command-feedback ${windNotice.isError ? 'is-error' : ''}`} role="status">
          {windNotice.message}
        </p>
      )}
      {aiDispatchResult && (
        <div className="ai-dispatch-result" role="status">
          <div>
            <strong>{aiDispatchResult.assigned_uav}</strong>
            <span>{aiDispatchResult.mission_name} · {Math.round(aiDispatchResult.confidence * 100)}% 置信度</span>
          </div>
          <p>{aiDispatchResult.reasoning}</p>
          <code>任务 {aiDispatchResult.task_id} · 空域审查通过</code>
        </div>
      )}
    </WorkspaceDialog>
  )
}
