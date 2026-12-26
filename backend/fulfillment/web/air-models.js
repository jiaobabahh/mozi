// Loaded only for a visible 3D map. No animation clock: a model never advances
// independently of the dispatch report, example timeline or replay cursor.
import {
  Scene, Group, PerspectiveCamera, WebGLRenderer, DirectionalLight, HemisphereLight,
  CanvasTexture, PlaneGeometry, MeshBasicMaterial, SRGBColorSpace,
  Mesh, MeshStandardMaterial, Float32BufferAttribute, Box3, Vector3, GLTFLoader, mergeGeometries
} from './vendor/three/three-air.js';

const rad=Math.PI/180;
let templates;

// Bake the GLB's rest pose and material colours once. Each marker then needs
// just one opaque draw call, plus the locker glass on the station.
function bake(root,grounded){
  root.updateMatrixWorld(true);
  const parts=[[],[]];
  root.traverse(node=>{
    if(!node.isMesh||node.material.visible===false)return;
    const {material}=node;
    const shape=node.geometry.clone().applyMatrix4(node.matrixWorld);
    const rgb=material.color.clone().add(material.emissive.clone().multiplyScalar(.32));
    const colors=new Float32Array(shape.attributes.position.count*3);
    for(let i=0;i<colors.length;i+=3)rgb.toArray(colors,i);
    shape.setAttribute('color',new Float32BufferAttribute(colors,3));
    parts[Number(material.transparent)].push(shape);
  });
  const model=new Group();
  parts.forEach((geometries,i)=>{
    if(!geometries.length)return;
    const shape=mergeGeometries(geometries);
    const finish=new MeshStandardMaterial({vertexColors:true,roughness:.59,metalness:.04,
      transparent:!!i,opacity:i ? .23 : 1,depthWrite:!i});
    model.add(new Mesh(shape,finish));
  });
  const bounds=new Box3().setFromObject(model),center=bounds.getCenter(new Vector3());
  const width=bounds.max.x-bounds.min.x;
  if(!Number.isFinite(width)||width<=0)throw Error('模型尺寸无效');
  for(const mesh of model.children){
    mesh.geometry.translate(-center.x,grounded?-bounds.min.y:-center.y,-center.z);
    mesh.geometry.scale(1/width,1/width,1/width);
  }
  return model;
}

async function loadModels(){
  const {scene}=await new GLTFLoader().loadAsync('/models/mozi-haitang.glb');
  const drone=scene.getObjectByName('MOZI_D-01'),cargo=scene.getObjectByName('Cargo');
  if(!drone||!cargo||!scene.getObjectByName('H1'))throw Error('配送站模型缺少必要部件');
  // The animation exports the package as a separate root so it can enter a locker.
  // Attach it in world space before removing the flight rig from the station.
  drone.attach(cargo);
  drone.removeFromParent();
  drone.position.set(0,0,0);
  drone.quaternion.identity();
  drone.scale.setScalar(1);
  return {station:bake(scene,true),drone:bake(drone,false)};
}

export async function prepareModels(){
  if(!templates)templates=loadModels().catch(error=>{templates=null;throw error});
  return templates;
}

// Cover the source model's fixed 海棠站 lettering when reusing the shell.
function nameplate(item,name){
  let plate=item.getObjectByName('site-name');
  if(!plate){
    const face=document.createElement('canvas');
    face.width=384;face.height=112;
    const map=new CanvasTexture(face);
    map.colorSpace=SRGBColorSpace;
    plate=new Mesh(new PlaneGeometry(.475/5.036,.14/5.036),new MeshBasicMaterial({map}));
    plate.position.set(-.475/5.036,(1.78+.217)/5.036,(.911-.214)/5.036);
    plate.name='site-name';
    item.add(plate);
  }
  if(plate.userData.label===name)return;
  plate.userData.label=name;
  const map=plate.material.map,ctx=map.image.getContext('2d');
  ctx.fillStyle='#064939';ctx.fillRect(0,0,384,112);
  ctx.fillStyle='#fff6db';ctx.font='bold 90px "Microsoft YaHei",sans-serif';
  ctx.textAlign='center';ctx.textBaseline='middle';
  ctx.fillText(name,192,56,365);
  map.needsUpdate=true;
}

export function createRenderer(canvas,context,models){
  const renderer=new WebGLRenderer({canvas,context,alpha:true,antialias:true});
  const scene=new Scene(),camera=new PerspectiveCamera();
  const sunlight=new DirectionalLight(0xfff3df,2.15),rim=new DirectionalLight(0xcafff7,1.85);
  sunlight.position.set(-4,6,6);
  rim.position.set(3,4,-3);
  scene.add(new HemisphereLight(0xfffcf3,0xaacfc7,1.75),sunlight,rim);
  const pool={station:[],drone:[]};
  function render(view,markers){
    const {w,h,ox,oy,distance,yaw,tilt}=view;
    // Supersample small map symbols even on 1x desktop monitors.
    const dpr=Math.min(Math.max(devicePixelRatio||1,1.5),2,Math.max(1,Math.sqrt(2400000/(w*h))));
    if(canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr))
      renderer.setSize(Math.round(w*dpr),Math.round(h*dpr),false);
    // Same pinhole and optical centre as air-geometry, including follow lead.
    // Height boost affects the anchor, never the dimensions of the vehicle.
    camera.fov=2*Math.atan(h/(2*distance))/rad;
    camera.near=distance*.015;
    camera.far=distance*50;
    camera.setViewOffset(w,h,w/2-ox,h/2-oy,w,h);
    const count={station:0,drone:0};
    for(const {kind,point:p,width,course,site} of markers){
      const index=count[kind]++;
      let item=pool[kind][index];
      if(!item){
        item=models[kind].clone();
        pool[kind].push(item);
        scene.add(item);
      }
      item.visible=true;
      if(site)nameplate(item,site.name);
      item.position.set((p.x-ox)/p.ratio,(oy-p.y)/p.ratio,-p.depth);
      // glTF +Y is up, +Z is south. The D-01 nose points along +Z.
      item.rotation.set((90-tilt)*rad,-(yaw+(kind==='drone'?180+course:0))*rad,0);
      item.scale.setScalar(width/p.ratio);
    }
    for(const kind of ['station','drone']){
      for(let i=count[kind];i<pool[kind].length;i++)pool[kind][i].visible=false;
    }
    renderer.render(scene,camera);
  }
  return {render,dispose(){
    for(const item of pool.station){
      const plate=item.getObjectByName('site-name');
      plate.geometry.dispose();plate.material.map.dispose();plate.material.dispose();
    }
    // The model geometries are shared with other views.
    renderer.dispose();
    if(!context.isContextLost())renderer.forceContextLoss();
  }};
}
