import fs from 'node:fs';
import path from 'node:path';
import {spawnSync} from 'node:child_process';
import {clientConfig} from './client-config.mjs';
const root=path.resolve(import.meta.dirname,'..');
const compiler=process.env.MOZI_P4_TSC || [root,path.resolve(root,'../frontend')]
  .map(dir=>path.join(dir,'node_modules/typescript/lib/tsc.js')).find(file=>fs.existsSync(file));
if(!compiler||!fs.existsSync(compiler)){
  console.error('请在小程序项目目录运行 npm ci，或设置 MOZI_P4_TSC 指向 typescript/lib/tsc.js。');
  process.exit(2);
}
const config=clientConfig(process.env);
const result=spawnSync(process.execPath,[compiler,'-p',path.join(root,'tsconfig.json')],{cwd:root,encoding:'utf8'});
process.stdout.write(result.stdout||'');process.stderr.write(result.stderr||'');
if(result.status!==0)process.exit(result.status||1);
function copy(p,relative=''){
  for(const e of fs.readdirSync(p,{withFileTypes:true})){
    const rel=path.join(relative,e.name),src=path.join(p,e.name),dst=path.join(root,'build/miniprogram',rel);
    if(e.isDirectory())copy(src,rel);else if(!e.name.endsWith('.ts')){fs.mkdirSync(path.dirname(dst),{recursive:true});fs.copyFileSync(src,dst);}
  }
}
copy(path.join(root,'miniprogram'));
fs.writeFileSync(path.join(root,'build/miniprogram/services/fulfillment-config.js'),
  'module.exports = '+JSON.stringify(config)+';\n');
await import('./icons.mjs');
console.log('PASS: strict TypeScript compilation and native assets copied (no dependency installation).');
