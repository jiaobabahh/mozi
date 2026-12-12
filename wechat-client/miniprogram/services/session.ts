/** Logical identity boundary only; no login, token acquisition or identity verification. */
export class SessionBoundary {
  private current:string|null;
  private listeners=new Set<(identity:string|null,identityChanged:boolean)=>void>();
  constructor(identity:string|null){this.current=identity}
  get identity(){return this.current}
  setIdentity(identity:string|null):void{
    if(identity===this.current)return;
    this.current=identity;this.listeners.forEach(listener=>listener(identity,true));
  }
  /** Retire requests for a credential/policy change without granting a new identity. */
  invalidate():void{this.listeners.forEach(listener=>listener(this.current,false))}
  subscribe(listener:(identity:string|null,identityChanged:boolean)=>void):()=>void{
    this.listeners.add(listener);return ()=>{this.listeners.delete(listener)};
  }
}
