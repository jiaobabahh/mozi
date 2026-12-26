// Optional rebuild only. Install three@0.170.0 and esbuild@0.21.5 in a scratch
// directory and set NODE_PATH to its node_modules. Runtime has no npm dependency.
const fs=require('node:fs');
const path=require('node:path');
const esbuild=require('esbuild');
const three=path.resolve(require.resolve('three'),'../..');
if(require(path.join(three,'package.json')).version!=='0.170.0')throw Error('Expected three 0.170.0');
const vendor=path.resolve(__dirname,'../backend/fulfillment/web/vendor/three');
const entry=`
  export {Scene, Group, PerspectiveCamera, WebGLRenderer, DirectionalLight, HemisphereLight,
    Mesh, MeshStandardMaterial, Float32BufferAttribute, Box3, Vector3, CanvasTexture,
    PlaneGeometry, MeshBasicMaterial, SRGBColorSpace} from 'three';
  export {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
  export {mergeGeometries} from 'three/addons/utils/BufferGeometryUtils.js';
`;
esbuild.buildSync({
  stdin:{contents:entry,resolveDir:path.dirname(three)},nodePaths:[path.dirname(three)],
  bundle:true,format:'esm',target:'es2020',minify:true,legalComments:'inline',
  banner:{js:'/*! three.js r170 | MIT | see LICENSE */'},outfile:path.join(vendor,'three-air.js')
});
fs.copyFileSync(path.join(three,'LICENSE'),path.join(vendor,'LICENSE'));
