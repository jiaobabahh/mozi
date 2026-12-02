const KEY = 'link-dispatch-v1'
function read() { return wx.getStorageSync(KEY) || [] }
function write(tasks) { wx.setStorageSync(KEY, tasks) }
function create(input) {
  const title = (input.title || '').trim()
  const url = (input.url || '').trim()
  if (!title) throw new Error('请填写任务标题')
  if (!/^https?:\/\/[^\s/?#]+(?:[/?#][^\s]*)?$/i.test(url)) throw new Error('请输入完整的 http 或 https 链接')
  const task = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 8), title, url, description: (input.description || '').trim(), assignee: '', status: 'open', createdAt: new Date().toLocaleString() }
  write([task, ...read()])
  return task
}
function transition(id, status, assignee) {
  const tasks = read()
  const task = tasks.find(item => item.id === id)
  if (!task) throw new Error('任务不存在')
  if (status === 'claimed' && task.status !== 'open') throw new Error('该任务已被领取')
  if (status === 'done' && task.status !== 'claimed') throw new Error('请先领取任务')
  task.status = status
  if (assignee) task.assignee = assignee
  write(tasks)
}
module.exports = { read, create, transition }
