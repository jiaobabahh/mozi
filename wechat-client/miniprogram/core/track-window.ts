import {ApiError, compareDecimal, executionIdentity, Gap, Sample, sharedIdentity, Snapshot, TrackPage} from './types';
export function stable(value:unknown):string {
  if(Array.isArray(value))return '['+value.map(stable).join(',')+']';
  if(value && typeof value==='object')return '{'+Object.keys(value).sort().map(k=>JSON.stringify(k)+':'+stable((value as Record<string,unknown>)[k])).join(',')+'}';
  return JSON.stringify(value) ?? 'null';
}
export function incrementDecimal(value:string):string {
  const digits=value.split('');let carry=1;
  for(let i=digits.length-1;i>=0&&carry;i--){const n=Number(digits[i])+carry;digits[i]=String(n%10);carry=n===10?1:0;}
  return (carry?'1':'')+digits.join('');
}
function mismatch():never {throw new ApiError(409,'CLIENT_WINDOW_MISMATCH')}
export function assertFirstPage(snapshot:Snapshot,page:TrackPage):void {
  if(page.view!=='USER'||page.schema_version!=='mozi.map.track.v1'||page.availability!=='AVAILABLE'
    ||sharedIdentity(snapshot)!==sharedIdentity(page)||page.coordinate_profile_id!==snapshot.coordinate_profile_id
    ||page.coordinate_publication_boundary!==snapshot.coordinate_publication_boundary) mismatch();
  if(snapshot.tracking_mode==='STATION_ONLY'){
    const cutoff=page.coverage.handover_cutoff_sample_seq;
    if(page.coverage.clipped_at_handover!==true || typeof cutoff!=='string' || compareDecimal(page.through_sample_seq,cutoff)>0)mismatch();
  }else if(!executionIdentity(snapshot)||executionIdentity(snapshot)!==executionIdentity(page))mismatch();
}
function windowKey(page:TrackPage):string {
  return stable([sharedIdentity(page),executionIdentity(page),page.coordinate_profile_id,page.coordinate_publication_boundary,
    page.through_sample_seq,page.publication_boundary,page.processed_execution_watermark,
    page.coverage.clipped_at_handover,page.coverage.handover_cutoff_sample_seq]);
}
export class TrackWindow {
  items:Sample[]=[];gaps:Gap[]=[];nextCursor:string|null=null;hasMore=true;hasGaps=false;
  private key:string|null=null;private seen=new Map<string,string>();private cursors=new Set<string>();
  private scannedThrough='0';
  append(snapshot:Snapshot,page:TrackPage,inputCursor?:string):void {
    assertFirstPage(snapshot,page);
    const key=windowKey(page);
    if(this.key!==null&&this.key!==key)mismatch();
    const from=page.coverage.scanned_from_seq,through=page.coverage.scanned_through_seq;
    if(typeof from!=='string'||typeof through!=='string'||compareDecimal(through,page.through_sample_seq)>0
      ||(page.has_more&&compareDecimal(through,this.scannedThrough)<=0)
      ||(this.key!==null&&from!==incrementDecimal(this.scannedThrough)))throw new ApiError(0,'INVALID_RESPONSE');
    if((page.has_more&&(!page.next_cursor||page.next_cursor===inputCursor||this.cursors.has(page.next_cursor)))
      ||(!page.has_more&&page.next_cursor!==null))throw new ApiError(0,'INVALID_RESPONSE');
    const pending:Sample[]=[];const newSeen=new Map(this.seen);
    let previous=this.items.length?this.items[this.items.length-1].sample_seq:'0';
    for(const sample of page.items){
      if(!sample||sample.stream_id!==page.stream_id||sample.stream_generation!==page.stream_generation
        ||sample.delivery_task_id!==page.delivery_task_id||sample.binding_generation!==page.binding_generation
        ||sample.execution_id!==page.execution_id||sample.execution_stream_id!==page.execution_stream_id
        ||sample.execution_generation!==page.execution_generation)mismatch();
      if(compareDecimal(sample.sample_seq,'0')<=0||compareDecimal(sample.sample_seq,page.through_sample_seq)>0)mismatch();
      const water=sample.sample_execution_watermark,head=page.processed_execution_watermark;
      if(!head||!water||water.execution_stream_id!==page.execution_stream_id||water.execution_generation!==page.execution_generation
        ||compareDecimal(water.execution_seq,head.execution_seq)>0)mismatch();
      if(!/[Zz]|[+-]\d\d:\d\d$/.test(sample.sampled_at)||!Number.isFinite(Date.parse(sample.sampled_at)))mismatch();
      const id=stable([sample.delivery_task_id,sample.binding_generation,sample.execution_stream_id,sample.execution_generation,sample.sample_seq]);
      const content=stable(sample);
      if(newSeen.has(id)){if(newSeen.get(id)!==content)throw new ApiError(409,'CLIENT_SAMPLE_CONFLICT');continue;}
      if(compareDecimal(sample.sample_seq,previous)<=0)mismatch();
      previous=sample.sample_seq;newSeen.set(id,content);pending.push(sample);
    }
    // Commit all page fields together only after every sample and bound has passed validation.
    this.key=key;this.items.push(...pending);this.seen=newSeen;this.gaps.push(...page.gaps);
    this.scannedThrough=through;
    this.hasGaps=this.hasGaps||!!page.gaps.length||!!page.coverage.has_gaps_through_page;
    this.nextCursor=page.next_cursor;this.hasMore=page.has_more;
    if(page.next_cursor)this.cursors.add(page.next_cursor);
  }
}
