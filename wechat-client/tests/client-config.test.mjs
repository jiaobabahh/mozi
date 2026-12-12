import test from 'node:test';
import assert from 'node:assert/strict';
import {clientConfig} from '../scripts/client-config.mjs';

test('本机默认使用访问码，配置 HTTPS 后启用微信登录，构建值不含服务端凭据',()=>{
  assert.deepEqual(clientConfig({}),{serviceOrigin:'',localPort:18081,wechatEnabled:false});
  const env={MOZI_FULFILLMENT_ORIGIN:' https://trial.example.org:8443/ ',MOZI_WECHAT_APP_SECRET:'private'};
  assert.deepEqual(clientConfig(env),{serviceOrigin:'https://trial.example.org:8443',localPort:18081,wechatEnabled:true});
  assert.equal(clientConfig({...env,MOZI_WECHAT_LOGIN:'0'}).wechatEnabled,false);
  assert.equal(clientConfig({MOZI_WECHAT_LOGIN:'1'}).wechatEnabled,true);
  assert.equal(clientConfig({MOZI_FULFILLMENT_ORIGIN:'HTTPS://TRIAL.Example.org/'}).serviceOrigin,'https://trial.example.org');
});

test('构建拒绝无效域名、端口、路径和登录开关',()=>{
  for(const url of ['/','http://example.org','https://localhost','https://127.0.0.1','https://example.org:65536',
    'https://example.org:0','https://x@example.org','https://example.org/api','https://example.org?x=1']){
    assert.throws(()=>clientConfig({MOZI_FULFILLMENT_ORIGIN:url}),/HTTPS/,url);
  }
  assert.throws(()=>clientConfig({MOZI_FULFILLMENT_PORT:'0'}),/端口/);
  assert.throws(()=>clientConfig({MOZI_WECHAT_LOGIN:'true'}),/MOZI_WECHAT_LOGIN/);
});
