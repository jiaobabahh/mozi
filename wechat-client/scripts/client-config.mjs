// Only public values returned here are included in the mini-program.
export function clientConfig(env){
  const configured=(env.MOZI_FULFILLMENT_ORIGIN||'').trim();
  const serviceOrigin=configured.replace(/\/$/,'').toLowerCase();
  const localPort=Number(env.MOZI_FULFILLMENT_PORT||18081);
  if(configured){
    const match=/^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?::([1-9]\d{0,4}))?$/i.exec(serviceOrigin);
    if(!match||Number(match[1])>65535)
      throw Error('真机配送服务需使用完整的 HTTPS 域名，不带路径、账号或查询参数');
  }
  const loginFlag=env.MOZI_WECHAT_LOGIN??(serviceOrigin?'1':'0');
  if(!['0','1'].includes(loginFlag))throw Error('MOZI_WECHAT_LOGIN 必须为 0 或 1');
  if(!Number.isInteger(localPort)||localPort<1||localPort>65535)throw Error('本地端口无效');
  return {serviceOrigin,localPort,wechatEnabled:!!serviceOrigin||loginFlag==='1'};
}
