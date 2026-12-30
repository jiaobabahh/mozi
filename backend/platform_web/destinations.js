// The rail, page finder and browser history all use these same public URLs.
// Business filters, identifiers and authentication stay out of navigation data.
const sections = [
  ['hub','低空配送平台',[
    ['home','运行中心','home','联动推演 业务订单 自选航线 示例任务 历史记录']
  ]],
  ['dispatch','调度工作台',[
    ['overview','运行总览','grid','低空配送监测台 配送地图 航线推演 资源值守'],
    ['tasks','任务调度','orders','订单 手动派单 搜索 配送 交接'],
    ['coordination','协同调度','route','合送 批量 午高峰'],
    ['resources','运力与站点','drone','设备 飞机 充电 取餐站'],
    ['incidents','异常处置','alert','故障 预警 事件 异常处理'],
    ['operations','运营分析','chart','数据 报表 调度仿真'],
    ['fleet','全局运力调度','layers','跨站 支援',true],
    ['advisor','调度决策助手','compass','建议 研判',true]
  ]],
  ['sky','SkyMind 三维仿真',[
    ['cities','配送城市','globe','地图 选择城市 地理 城市场景'],
    ['delivery','实时配送','flight','联动推演 运行 飞行 机队 历史回放'],
    ['overview','指挥总览','radar','指挥中心 空地协同 意图派单 AI 遥测'],
    ['experiment','算法实验','flask','实验室 场景 方案 比较 回放'],
    ['benchmark','算法评估','bars','对比 性能 存档 评测']
  ]]
];

export const destinations = sections.flatMap(([area,group,rows]) =>
  rows.map(([page,label,icon,words,extra],index) => ({
    area, group, page, label, icon, extra, key:area+'/'+page,
    target:index===0?area:null,
    href:area==='hub'?'/':'/'+area+(index===0?'':'#'+page),
    terms:[group,label,words,area,page].join(' ').toLowerCase()
  }))
);

export function currentPage(area,hash) {
  const token=hash.replace(/^#/,'');
  const name=area==='sky'&&/^run=[a-f0-9]{32}$/.test(token)?'delivery':token;
  return destinations.find(item=>item.area===area && item.page===name) ||
    destinations.find(item=>item.area===area);
}

export function searchPages(input) {
  const words=input.trim().toLowerCase().split(/\s+/);
  return destinations.filter(item=>words.every(word=>item.terms.includes(word)));
}
