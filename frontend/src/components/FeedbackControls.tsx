import { useState } from 'react'
import { Vibrate, Volume2, VolumeX } from 'lucide-react'
import { feedback, getFeedbackSettings, setFeedbackSettings } from '../services/interactionFeedback'

export function FeedbackControls() {
  const [settings, setSettings] = useState(getFeedbackSettings)
  const vibrationAvailable = typeof navigator.vibrate === 'function'
  const toggle = (key: 'sound' | 'vibration') => {
    const next = { ...settings, [key]: !settings[key] }
    setFeedbackSettings(next)
    setSettings(next)
    if (next[key]) feedback('tap')
  }
  return (
    <div className="feedback-controls" data-feedback-settings aria-label="操作反馈设置">
      <button className="mode-toggle" type="button" aria-pressed={settings.sound}
        aria-label="操作提示音" title={settings.sound ? '关闭操作提示音' : '开启操作提示音'}
        onClick={() => toggle('sound')}>
        {settings.sound ? <Volume2 size={14} /> : <VolumeX size={14} />}
        <span>声音{settings.sound ? '开' : '关'}</span>
      </button>
      <button className="mode-toggle" type="button" aria-pressed={vibrationAvailable && settings.vibration}
        disabled={!vibrationAvailable}
        aria-label="操作震动" title={vibrationAvailable ? '操作震动（需设备支持）' : '当前浏览器不支持震动'}
        onClick={() => toggle('vibration')}>
        <Vibrate size={14} /><span>{vibrationAvailable ? `震动${settings.vibration ? '开' : '关'}` : '震动不可用'}</span>
      </button>
    </div>
  )
}
