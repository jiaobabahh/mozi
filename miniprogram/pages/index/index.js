const tasks = require('../../utils/tasks')
const labels = { open: '待领取', claimed: '进行中', done: '已完成' }
Page({
  data: { view: 'list', filter: 'all', tasks: [], visible: [], counts: {}, form: {}, current: null, tabs: [{ id: 'all', label: '全部' }, { id: 'open', label: '待领取' }, { id: 'claimed', label: '进行中' }, { id: 'done', label: '已完成' }] },
  onLoad(options) { this.refresh(); if (options.id) this.openTask(options.id) },
  onShow() { this.refresh() },
  refresh() {
    const all = tasks.read().map(task => ({ ...task, statusLabel: labels[task.status] }))
    const current = this.data.current && all.find(task => task.id === this.data.current.id)
    this.setData({ tasks: all, visible: all.filter(task => this.data.filter === 'all' || task.status === this.data.filter), counts: { open: all.filter(t => t.status === 'open').length, claimed: all.filter(t => t.status === 'claimed').length, done: all.filter(t => t.status === 'done').length }, current: current || null })
  },
  filter(event) { this.setData({ filter: event.currentTarget.dataset.id }); this.refresh() },
  publish() { this.setData({ view: 'form', form: {} }) },
  back() { this.setData({ view: 'list', current: null }); this.refresh() },
  input(event) { this.setData({ ['form.' + event.currentTarget.dataset.field]: event.detail.value }) },
  submit() {
    try { const task = tasks.create(this.data.form); this.refresh(); this.openTask(task.id); wx.showToast({ title: '任务已发布' }) }
    catch (error) { wx.showToast({ title: error.message, icon: 'none' }) }
  },
  detail(event) { this.openTask(event.currentTarget.dataset.id) },
  openTask(id) {
    const task = this.data.tasks.find(item => item.id === id)
    if (!task) { wx.showModal({ title: '未找到任务', content: '当前是本机演示版，分享的任务暂不能在其他设备同步。', showCancel: false }); return }
    this.setData({ current: task, view: 'detail' })
  },
  copy(event) { wx.setClipboardData({ data: event.currentTarget.dataset.url }) },
  claim() {
    wx.showModal({ title: '领取任务', content: '', editable: true, placeholderText: '填写你的姓名', success: result => {
      if (!result.confirm) return
      const name = (result.content || '').trim()
      if (!name) { wx.showToast({ title: '请填写姓名', icon: 'none' }); return }
      this.change('claimed', name)
    } })
  },
  complete() { wx.showModal({ title: '确认完成任务？', content: '请确认已完成链接中的工作。', success: result => { if (result.confirm) this.change('done') } }) },
  change(status, name) { try { tasks.transition(this.data.current.id, status, name); this.refresh(); wx.showToast({ title: status === 'done' ? '已完成' : '领取成功' }) } catch (error) { wx.showToast({ title: error.message, icon: 'none' }) } },
  onShareAppMessage() { const task = this.data.current; return { title: task ? task.title : '链接派单 · 查看任务', path: '/pages/index/index' + (task ? '?id=' + encodeURIComponent(task.id) : '') } }
})
