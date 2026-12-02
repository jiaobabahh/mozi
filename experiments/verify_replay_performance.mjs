/** Compare every stored checkpoint and each between-checkpoint position to the
 * frozen pre-optimization reader. GET only; no simulation/planner is invoked. */
import fs from 'node:fs'
import path from 'node:path'
import { pathToFileURL } from 'node:url'
import assert from 'node:assert/strict'
import crypto from 'node:crypto'
const root=process.cwd(),out=path.resolve(process.argv[2])
const serviceDir=path.join(root,'frontend/src/services')
const frozen=fs.readFileSync(path.join(out,'source/before/frontend/src/services/historyReplay.ts'),'utf8')
const resolved=frozen.replaceAll("'./deliveryHistory.ts'",JSON.stringify(pathToFileURL(path.join(serviceDir,'deliveryHistory.ts')).href))
 .replaceAll("'./api.ts'",JSON.stringify(pathToFileURL(path.join(serviceDir,'api.ts')).href))
const oldFile=path.join(out,'reader-before-resolved.ts');fs.writeFileSync(oldFile,resolved)
const before=await import(pathToFileURL(oldFile).href)
const after=await import(pathToFileURL(path.join(serviceDir,'historyReplay.ts')).href)
const ids=['fe06a5f0dde74371af046c9558605f8f','339f2a36f38e4de68e0c9671817494e9','b8a8ff4df6c44db2ad6edd489efdf6d4']
const rows=[]
for(const id of ids){
 const base=`http://127.0.0.1:5177/api/delivery/history/${id}`
 const request=async url=>{const r=await fetch(url);assert.equal(r.status,200);return r.json()}
 const detail=await request(base)
 const pages=async kind=>{const all=[];let cursor=0;while(true){const p=await request(`${base}/${kind}?${kind==='frames'?'after_seq':'after_id'}=${cursor}&limit=1000`);all.push(...p[kind]);if(!p.has_more)break;cursor=p[kind==='frames'?'next_after_seq':'next_after_id']}return all}
 const [frames,events]=await Promise.all([pages('frames'),pages('events')])
 const a=before.prepareReplay(detail,frames,events),b=after.prepareReplay(detail,frames,events)
 const dataHash=()=>crypto.createHash('sha256').update(JSON.stringify({detail,frames,events})).digest('hex')
 const original=dataHash();let checked=0
 for(let i=0;i<frames.length;i++){
  for(const at of [frames[i].time,...i+1<frames.length?[(frames[i].time+frames[i+1].time)/2]:[]]){
   assert.deepEqual(after.readReplay(b,at),before.readReplay(a,at),`${id} time=${at}`);checked++
  }
 }
 for(const event of events)assert.deepEqual(after.readReplay(b,event.time),before.readReplay(a,event.time),`${id} event=${event.id}`)
 const t=performance.now(),oldTrails=before.buildReplayTrails(a),beforeMs=performance.now()-t
 const s=performance.now(),newTrails=after.buildReplayTrails(b),afterMs=performance.now()-s
 assert.deepEqual(newTrails,oldTrails);assert.equal(dataHash(),original)
 const allEvents=[];for(let page=0;page<Math.ceil(events.length/100);page++)allEvents.push(...after.historyEventsPage(b.events,page).events)
 assert.deepEqual(allEvents,b.events)
 rows.push({id,frames:frames.length,events:events.length,timesChecked:checked,eventTimesChecked:events.length,trails:oldTrails.length,beforeTrailMs:beforeMs,afterTrailMs:afterMs,dataSha256:original,allViewsAndTrailsEqual:true,allEventPagesComplete:true})
 console.log('VERIFIED',id,checked,'times,',events.length,'event positions')
}
fs.writeFileSync(path.join(out,'replay-equivalence.json'),JSON.stringify(rows,null,2))
