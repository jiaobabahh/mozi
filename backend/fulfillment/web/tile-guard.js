// OSM can return a decodable, HTTP 200 "Access blocked" tile. Its left edge
// contains a continuous black/yellow hazard stripe. Check that narrow strip
// before displaying any OSM pixels, including vertically flipped ImageBitmaps.
let probe;
export function blockedMapTile(image) {
  const width=image.naturalWidth||image.width, height=image.naturalHeight||image.height;
  if(width<128||height<128)return false;
  try{
    if(!probe){
      const canvas=document.createElement('canvas');
      canvas.width=24;
      canvas.height=128;
      probe=canvas.getContext('2d',{willReadFrequently:true});
    }
    probe.imageSmoothingEnabled=false;
    probe.clearRect(0,0,24,128);
    probe.drawImage(image,0,0,width*24/256,height,0,0,24,128);
    const pixels=probe.getImageData(0,0,24,128).data;
    let stripes=0;
    for(let x=0;x<24;x++){
      let black=0,yellow=0,changes=0,last=0;
      for(let i=x*4;i<pixels.length;i+=24*4){
        if(pixels[i+3]<240)continue;
        const r=pixels[i],g=pixels[i+1],b=pixels[i+2];
        const tone=Math.max(r,g,b)<44?1:r>190&&g>170&&b<85?2:0;
        if(!tone)continue;
        if(tone===1)black++;else yellow++;
        if(last && last!==tone)changes++;
        last=tone;
      }
      if(black>=40&&yellow>=40&&black+yellow>=102&&changes>=10){
        if(++stripes>=4)return true;
      }else stripes=0;
    }
    return false;
  }catch{
    // Only checked, CORS-enabled imagery uses the probe. Never present an
    // uninspectable response as a successful download.
    probe=null;
    return true;
  }
}
