import fs from 'node:fs';import path from 'node:path';import zlib from 'node:zlib';
const root=path.resolve(import.meta.dirname,'..');
function crc(buffer){let n=0xffffffff;for(const b of buffer){n^=b;for(let i=0;i<8;i++)n=(n>>>1)^((n&1)?0xedb88320:0);}return (n^0xffffffff)>>>0;}
function chunk(type,data){const name=Buffer.from(type),length=Buffer.alloc(4),check=Buffer.alloc(4);length.writeUInt32BE(data.length);check.writeUInt32BE(crc(Buffer.concat([name,data])));return Buffer.concat([length,name,data,check]);}
for(const [name,color] of Object.entries({station:[255,195,103],handover:[144,89,46],drone:[19,108,127],store:[25,113,96]})){
  const raw=Buffer.alloc(32*(1+32*4));
  for(let y=0;y<32;y++)for(let x=0;x<32;x++){const n=y*(1+128)+1+x*4,d=(x-15.5)**2+(y-15.5)**2;
    const corner=Math.max(0,Math.abs(x-15.5)-9)**2+Math.max(0,Math.abs(y-15.5)-9)**2;
    if((name==='station'||name==='store')?corner<23:d<210){raw[n]=color[0];raw[n+1]=color[1];raw[n+2]=color[2];raw[n+3]=255;}
    const symbol=name==='station'?x>=10&&x<=21&&y>=10&&y<=21:
      name==='handover'?Math.abs(x-15.5)+Math.abs(y-15.5)<7:
      name==='store'?(y>=10&&y<=12&&x>=8&&x<=23)||(y>=14&&y<=23&&(x===10||x===21||y===23&&x>=10&&x<=21)):
      (Math.abs(x-y)<2||Math.abs(x+y-31)<2)&&d<70;
    if(symbol){const ink=name==='station'?48:255;raw[n]=ink;raw[n+1]=ink;raw[n+2]=ink;raw[n+3]=255;}}
  const ihdr=Buffer.alloc(13);ihdr.writeUInt32BE(32,0);ihdr.writeUInt32BE(32,4);ihdr[8]=8;ihdr[9]=6;
  const png=Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]),chunk('IHDR',ihdr),chunk('IDAT',zlib.deflateSync(raw)),chunk('IEND',Buffer.alloc(0))]);
  const destination=path.join(root,'build/miniprogram/assets',name+'.png');fs.mkdirSync(path.dirname(destination),{recursive:true});fs.writeFileSync(destination,png);
}
