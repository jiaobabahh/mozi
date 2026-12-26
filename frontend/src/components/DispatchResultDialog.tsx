import { WorkspaceDialog } from './WorkspaceDialog'
import { Award, FileCheck2, X } from 'lucide-react'
import type { DispatchResult } from '../types'
import type { ViewMode } from './ClientTopBar'

interface Props {
  viewMode: ViewMode
  dispatchResult: DispatchResult | null
  dispatchError: string | null
  onClose: () => void
  onRefreshTasks: () => void
}

export function DispatchResultDialog({ viewMode, dispatchResult, dispatchError, onClose, onRefreshTasks }: Props) {
  if (!dispatchResult && !dispatchError) return null

  return (
    <WorkspaceDialog kind="result" onClose={onClose}>
      <header className="dispatch-modal-header">
        <div>
          <span className="dispatch-kicker">
            {viewMode === 'client' ? '医疗物资投递 · 合规审批' : 'CAAC / UOM · CONTRACT NET'}
          </span>
          <h2 id="dispatch-modal-title">
            <Award size={17} />
            {viewMode === 'client' ? '任务合规审核结果' : '合规申报与智能竞标结果'}
          </h2>
        </div>
        <button
          className="dispatch-close-button"
          type="button"
          aria-label="关闭派单结果"
          onClick={onClose}
        >
          <X size={16} />
        </button>
      </header>
      {dispatchError ? (
        <div className="dispatch-error" role="alert">
          <p>{dispatchError}</p>
          <p>请求可能已被受理。请先刷新任务确认结果，再决定是否重新派单。</p>
          <button type="button" onClick={onRefreshTasks}>刷新任务并查看结果</button>
        </div>
      ) : dispatchResult?.status === 'SUCCESS' ? (
        <>
          <div className="dispatch-clearance">
            <div>
              <FileCheck2 size={14} />
              {viewMode === 'client' ? '民航合规审核 · 已批准' : '空域计划合规 · 已签发批文'}
            </div>
            {viewMode === 'expert' && (
              <>
                <code>{dispatchResult.clearance_token}</code>
                <span>任务编号 {dispatchResult.task_id}</span>
              </>
            )}
          </div>
          <div className="dispatch-winner">
            <span>{viewMode === 'client' ? '执行飞行器' : '中标飞行器'}</span>
            <strong>{dispatchResult.winner_id}</strong>
            <span>综合报价 {dispatchResult.winning_cost?.toFixed(2)}</span>
          </div>
          {viewMode === 'expert' && <BidTable result={dispatchResult} />}
          <p className="dispatch-note">
            {viewMode === 'client'
              ? '任务已受理并派单，等待配送结果。可在下方任务进度中查看执行状态。'
              : '中标任务已签约下发；任务航线已更新，可在地图及任务列表中查看。'}
          </p>
        </>
      ) : dispatchResult ? (
        <>
          <p className="dispatch-error" role="alert">
            合规派单未获批准：{dispatchResult.reason ?? '没有符合条件的竞标机体'}
          </p>
          {viewMode === 'expert' && dispatchResult.all_bids.length > 0 && (
            <BidTable result={dispatchResult} />
          )}
        </>
      ) : null}
    </WorkspaceDialog>
  )
}

function BidTable({ result }: { result: DispatchResult }) {
  return (
    <div className="dispatch-bids">
      <div className="dispatch-bids-heading">
        <span>机队合规审查与开标明细</span>
        <span>{result.all_bids.filter((bid) => bid.qualified).length} 家合格投标</span>
      </div>
      {result.all_bids.map((bid) => (
        <article
          className={`dispatch-bid ${bid.uav_id === result.winner_id ? 'winner' : ''} ${bid.qualified ? '' : 'disqualified'}`}
          key={bid.uav_id}
        >
          <div>
            <strong>{bid.uav_id}</strong>
            {bid.uav_id === result.winner_id && <span className="winner-tag">中标</span>}
            {!bid.qualified && <span className="disqualified-tag">资格熔断</span>}
          </div>
          <span>
            {bid.qualified
              ? `报价 ${bid.bid_cost?.toFixed(2)} · ${bid.distance_km?.toFixed(1)} 公里`
              : bid.disqualify_reason ?? '未通过合规审查'}
          </span>
        </article>
      ))}
    </div>
  )
}
