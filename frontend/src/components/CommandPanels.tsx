import { type ReactNode } from 'react'
import { CircleHelp, X } from 'lucide-react'
import { onPlatform } from '../services/platformTransport'
import { FloatingPanel } from './FloatingPanel'
import { WorkspaceModal } from './WorkspaceDialog'

interface Props {
  expert: boolean
  onClose: () => void
}

export function CommandGuide({ expert, onClose }: Props) {
  return <WorkspaceModal titleId="mz-guide-heading" onClose={onClose}>
    <section className="mz-guide">
      <header>
        <h2 id="mz-guide-heading"><CircleHelp size={19} />{expert ? '专家模式操作指南' : '指挥总览操作指南'}</h2>
        <button aria-label="关闭操作指南" type="button" onClick={onClose}><X size={16} /></button>
      </header>
      <dl>
        <dt>{expert ? '切换监看对象' : '定位飞行器'}</dt>
        <dd>{expert ? '选择机队、任务、防撞或接驳查看对应详情。选择地图可获得更多显示空间。'
          : '选“全城”查看机队分布，也可以切换到单个片区。展开任务后选择一笔任务，地图会跟随执行飞行器。'}</dd>
        <dt>{expert ? '发起仿真任务' : '体验配送场景'}</dt>
        <dd>{expert ? '在“操作”中选择接驳、应急任务或意图派单。意图派单使用本地规则，提交后会改变仿真任务。'
          : '在地图左下角打开“场景”并选择一次演示。想核对业务订单时，请从“任务调度”里的订单发起三维推演。'}</dd>
        <dt>返回与跳转</dt>
        <dd>按 Esc 关闭当前窗口或收起地图。按 Ctrl + K 搜索页面，使用方向键选择，按 Enter 打开。</dd>
      </dl>
      <p>这里使用合成仿真数据，操作不会给业务订单派单。</p>
    </section>
  </WorkspaceModal>
}

export function CommandFleet({ expert, open, onClose, children }: Props & { open: boolean; children: ReactNode }) {
  const content = <>
    {!expert && <div className="client-fleet-heading">
      <strong id="mz-fleet-heading">机队与空域详情</strong>
      <button type="button" onClick={onClose} aria-label="关闭机队详情"><X size={16} /></button>
    </div>}
    {children}
  </>
  if (onPlatform() && !expert) {
    return open ? <WorkspaceModal titleId="mz-fleet-heading" onClose={onClose}>
      <aside className="left-rail mz-fleet">{content}</aside>
    </WorkspaceModal> : null
  }
  return <FloatingPanel managed={expert} as="aside" className={'left-rail' + (open ? ' is-client-open' : '')}
    title="机队与空域信息" keepHeightOnMove>{content}</FloatingPanel>
}
