<script lang="ts">
 import {onMount,untrack} from 'svelte';
 import * as THREE from 'three';
 import {OrbitControls} from 'three/examples/jsm/controls/OrbitControls.js';
 import type {WireFrame} from '../core';
 import {CellField,LAYERS,ROW,column} from './cell-field';
 import {cellColor,heightColor,legends,type View} from './views';
 import {ShadeGrid} from './shade';
 import {drawableSize} from './viewport';
 import {createChaseState,observePose,chaseTargets,chaseAlpha} from './chase-camera';

 export type Camera='follow'|'top'|'free';
 let {frame=null,view='objects',camera='follow',selected=null,inset=0,onCamera=()=>{},onPick=()=>{},onField=()=>{}}=$props<{
  frame:WireFrame|null;view:View;camera:Camera;selected:Float32Array|null;
  /** Width in pixels covered by a panel on the right; the scene centres in the rest. */
  inset?:number;
  onCamera?:(value:Camera)=>void;onPick?:(row:Float32Array|null,layers:Float32Array|null)=>void;onField?:(field:CellField)=>void;
 }>();
 const NIGHT=0x080c12,POINTS=100_000;
 let host:HTMLDivElement,failure=$state(''),ready=$state(false);
 let renderer:THREE.WebGLRenderer,lens:THREE.PerspectiveCamera,controls:OrbitControls;
 let tiles:THREE.InstancedBufferGeometry,tileMesh:THREE.Mesh,scan:THREE.Points,rings:THREE.Group,car:THREE.Group,sweep:number|null=null,marker:THREE.LineSegments;
 const field=new CellField(),shade=new ShadeGrid();
 const place=new Float32Array(field.capacity*4),tall=new Float32Array(field.capacity),paint=new Uint8Array(field.capacity*4);
 const spots=new Float32Array(POINTS*3),tint=new Uint8Array(POINTS*3);
 const chase=createChaseState(),aim=new Float64Array(6),eye=new THREE.Vector3(),look=new THREE.Vector3();
 let snap=true,posed=false,road=0,width=0,height=0;
 // LiDAR height above the road, used to seat the vehicle and the height scale.
 const SENSOR_ABOVE_ROAD_M=1.9;

 // Each block is lit by a low sun and an open sky, darkens towards its foot
 // and fades into the night with distance. `aPaint.a` is the light reaching it.
 const vertex=`attribute vec4 aPlace;attribute float aTall;attribute vec4 aPaint;
uniform vec3 uCar;uniform float uSweep,uSwell;varying vec3 vPaint;varying float vFar;varying float vRise;varying float vLit;varying vec2 vTile;varying float vTop;
void main(){float away=distance(aPlace.xz,uCar.xz),shown=smoothstep(0.,14.,uSweep-away);
float flatTile=step(aTall,.02),wide=aPlace.w*mix(.94,uSwell,flatTile);
float tall=max(aTall*shown*shown*(3.-2.*shown),.02);
vec3 at=vec3(position.x*wide+aPlace.x,(position.y+.5)*tall+aPlace.y,position.z*wide+aPlace.z);
float face=normal.y>.5?1.:normal.x>.5?.74:normal.z<-.5?.62:.4;
vTop=step(.5,normal.y);vTile=position.xz;vRise=(position.y+.5)*tall;
vLit=mix(mix(.75,1.,aPaint.a),aPaint.a,vTop)*face;
float pool=mix(1.22,.7,smoothstep(6.,75.,away)),edge=smoothstep(0.,3.,uSweep-away)*(1.-smoothstep(3.,16.,uSweep-away));
vPaint=aPaint.rgb*pool+vec3(.18,.85,.95)*edge*.55;
if(shown<=0.)at=vec3(0.,-1e5,0.);
vec4 seen=modelViewMatrix*vec4(at,1.);vFar=-seen.z;gl_Position=projectionMatrix*seen;}`;
 const fragment=`varying vec3 vPaint;varying float vFar;varying float vRise;varying float vLit;varying vec2 vTile;varying float vTop;uniform vec3 uNight;uniform vec2 uFade;
void main(){float foot=mix(mix(.5,1.,smoothstep(0.,1.6,vRise)),1.,vTop);
vec3 lit=vPaint*(vec3(.24,.28,.36)+vec3(.84,.79,.70)*vLit)*foot;
gl_FragColor=vec4(mix(lit,uNight,smoothstep(uFade.x,uFade.y,vFar)),1.);}`;
 const fade={value:new THREE.Vector2(90,190)},vehicle={value:new THREE.Vector3()},reach={value:1e4},swell={value:1};

 function floats(bytes:Uint8Array,offset:number,count:number):Float32Array{
  const start=bytes.byteOffset+offset;
  return start%4?new Float32Array(bytes.slice(offset,offset+count*4).buffer):new Float32Array(bytes.buffer,start,count);
 }
 function resize():boolean{
  const size=drawableSize(host.clientWidth,host.clientHeight);if(!size)return false;
  if(size.width===width&&size.height===height)return true;
  ({width,height}=size);renderer.setSize(width,height);lens.aspect=width/height;lens.setViewOffset(width,height,width>820?inset/2:0,0,width,height);return true;
 }
 function repaint():void{
  if(!ready)return;
  const {rows,layers,count}=field;
  shade.begin(chase.x,chase.y);
  for(let i=0;i<count;i++){
   const {base,height}=column(rows[i*ROW+2],layers,i*LAYERS);
   if(height>.2)shade.raise(rows[i*ROW],rows[i*ROW+1],base+height);
  }
  for(let i=0;i<count;i++){
   const o=i*ROW,{base,height}=column(rows[o+2],layers,i*LAYERS);
   place[i*4]=rows[o];place[i*4+1]=base;place[i*4+2]=-rows[o+1];place[i*4+3]=rows[o+3];tall[i]=height;
   const c=cellColor(view,rows,o,road,base,height);
   paint[i*4]=c[0]*255;paint[i*4+1]=c[1]*255;paint[i*4+2]=c[2]*255;paint[i*4+3]=shade.light(rows[o],rows[o+1],base+height)*255;
  }
  tiles.instanceCount=count;
  for(const [name,size] of [['aPlace',4],['aTall',1],['aPaint',4]] as const){
   const attribute=tiles.getAttribute(name) as THREE.InstancedBufferAttribute;
   attribute.clearUpdateRanges();if(count){attribute.addUpdateRange(0,count*size);attribute.needsUpdate=true;}
  }
  tileMesh.visible=view!=='scan';scan.visible=view==='scan';rings.visible=view==='detail';
  // Neighbouring scan lines close up into a road surface. Never where that
  // would misstate the map: how big a cell is, or which ground was seen.
  swell.value=view==='detail'||view==='drivable'?.94:1.9;
 }
 function showScan(next:WireFrame):void{
  const section=next.metadata.points,count=Math.min(section.count,POINTS);
  const rows=floats(next.payload,section.offset,count*17);
  for(let i=0;i<count;i++){
   const o=i*17;spots[i*3]=rows[o];spots[i*3+1]=rows[o+2];spots[i*3+2]=-rows[o+1];
   const c=heightColor(rows[o+2]-road);for(let j=0;j<3;j++)tint[i*3+j]=Math.min(255,c[j]*330);
  }
  scan.geometry.setDrawRange(0,count);
  for(const name of ['position','color'])if(count)(scan.geometry.getAttribute(name) as THREE.BufferAttribute).needsUpdate=true;
 }
 function apply():void{
  if(!ready)return;
  if(!frame){field.clear();posed=false;snap=true;scan.geometry.setDrawRange(0,0);car.visible=false;repaint();onField(field);return;}
  const {metadata:meta,payload}=frame;
  const section=meta.physical_layers;
  if(!field.push(meta,floats(payload,meta.cells.offset,meta.cells.count*ROW),section?floats(payload,section.offset,section.count*LAYERS):null))return;
  if(meta.pose?.length===16){
   if(observePose(chase,meta.generation,meta.index,meta.pose)&&!posed)snap=true;
   if(!posed&&!matchMedia('(prefers-reduced-motion: reduce)').matches)sweep=performance.now();
   posed=true;road=meta.pose[11]-SENSOR_ABOVE_ROAD_M;
   for(const thing of [car,rings]){thing.position.set(meta.pose[3],road+.04,-meta.pose[7]);thing.rotation.y=Math.atan2(chase.hy,chase.hx);}
   car.visible=true;vehicle.value.copy(car.position);
   if(camera==='top'&&!snap){const dx=meta.pose[3]-controls.target.x,dz=-meta.pose[7]-controls.target.z;lens.position.x+=dx;lens.position.z+=dz;controls.target.x+=dx;controls.target.z+=dz;}
  }
  showScan(frame);repaint();onField(field);
  if(snap&&camera!=='follow')frameUp();
 }
 function frameUp():void{
  if(!posed)return;
  const x=chase.x,z=-chase.y;
  if(camera==='top'){controls.target.set(x,road,z);lens.position.set(x,road+120,z+.01);snap=false;}
  else if(camera==='free'&&snap){chaseTargets(chase,aim);lens.position.set(aim[0],aim[1],aim[2]);controls.target.set(aim[3],aim[4],aim[5]);snap=false;}
  controls.update();
 }
 $effect(()=>{frame;ready;untrack(apply);});
 $effect(()=>{view;untrack(repaint);});
 $effect(()=>{camera;ready;untrack(()=>{if(ready&&camera!=='free'){snap=true;frameUp();}});});
 $effect(()=>{
  const row=selected;if(!ready)return;
  marker.visible=!!row;if(!row)return;
  const size=Math.max(row[3],.05)*1.02,high=Math.max(row[15]-row[14]||0,.1)+.1;
  marker.scale.set(size,high,size);marker.position.set(row[0],(Number.isFinite(row[14])?row[14]:row[2])+high/2-.05,-row[1]);
 });
 /** A side profile given width: enough of a car to read as one. */
 const body=(outline:[number,number][],across:number,color:number,shine:number)=>{
  const shape=new THREE.Shape(outline.map(([x,y])=>new THREE.Vector2(x,y)));
  const form=new THREE.ExtrudeGeometry(shape,{depth:across-.16,bevelEnabled:true,bevelSize:.08,bevelThickness:.08,bevelSegments:3});
  form.translate(0,0,-(across-.16)/2);
  return new THREE.Mesh(form,new THREE.MeshStandardMaterial({color,roughness:shine,metalness:.25}));
 };
 const label=(words:string)=>{
  const sheet=document.createElement('canvas');sheet.width=192;sheet.height=64;
  const pen=sheet.getContext('2d')!;pen.font='600 34px Inter, sans-serif';pen.textAlign='center';pen.textBaseline='middle';
  pen.lineWidth=10;pen.strokeStyle='#080c12';pen.strokeText(words,96,32);pen.fillStyle='#d9f8ff';pen.fillText(words,96,32);
  const sprite=new THREE.Sprite(new THREE.SpriteMaterial({map:new THREE.CanvasTexture(sheet),depthTest:false,transparent:true,sizeAttenuation:false}));
  sprite.scale.set(.09,.03,1);sprite.renderOrder=3;return sprite;
 };
 onMount(()=>{
  // Colours are authored for the screen; keep three.js from converting them.
  THREE.ColorManagement.enabled=false;
  try{renderer=new THREE.WebGLRenderer({antialias:true,preserveDrawingBuffer:true});}
  catch{failure='This computer could not start 3D graphics. Update the graphics driver, then reopen Veyra.';return;}
  renderer.outputColorSpace=THREE.LinearSRGBColorSpace;renderer.setPixelRatio(Math.min(devicePixelRatio,2));
  const scene=new THREE.Scene();scene.background=new THREE.Color(NIGHT);
  lens=new THREE.PerspectiveCamera(46,1,.3,900);
  resize();host.appendChild(renderer.domElement);
  controls=new OrbitControls(lens,renderer.domElement);controls.enableDamping=true;controls.maxPolarAngle=Math.PI/2-.03;controls.maxDistance=260;controls.minDistance=3;
  const box=new THREE.BoxGeometry(1,1,1);
  tiles=new THREE.InstancedBufferGeometry();tiles.index=box.index;tiles.setAttribute('position',box.getAttribute('position'));tiles.setAttribute('normal',box.getAttribute('normal'));
  const dynamic=<T extends THREE.BufferAttribute>(attribute:T)=>attribute.setUsage(THREE.DynamicDrawUsage) as T;
  tiles.setAttribute('aPlace',dynamic(new THREE.InstancedBufferAttribute(place,4)));tiles.setAttribute('aTall',dynamic(new THREE.InstancedBufferAttribute(tall,1)));tiles.setAttribute('aPaint',dynamic(new THREE.InstancedBufferAttribute(paint,4,true)));
  tiles.instanceCount=0;
  const material=new THREE.ShaderMaterial({vertexShader:vertex,fragmentShader:fragment,uniforms:{uNight:{value:new THREE.Color(NIGHT)},uFade:fade,uCar:vehicle,uSweep:reach,uSwell:swell}});
  tileMesh=new THREE.Mesh(tiles,material);tileMesh.frustumCulled=false;scene.add(tileMesh);
  const cloud=new THREE.BufferGeometry();cloud.setAttribute('position',dynamic(new THREE.BufferAttribute(spots,3)));cloud.setAttribute('color',dynamic(new THREE.BufferAttribute(tint,3,true)));cloud.setDrawRange(0,0);
  scan=new THREE.Points(cloud,new THREE.PointsMaterial({size:1.7*renderer.getPixelRatio(),sizeAttenuation:false,vertexColors:true}));scan.frustumCulled=false;scene.add(scan);
  // Where the cell size changes with distance: 10, 30 and 60 m, 100 m edge.
  rings=new THREE.Group();
  for(const radius of [10,30,60,100]){const ring=new THREE.Mesh(new THREE.RingGeometry(radius*.9985,radius*1.0015,200),new THREE.MeshBasicMaterial({color:0xd9f8ff,transparent:true,opacity:.6,side:THREE.DoubleSide,depthTest:false}));ring.rotation.x=-Math.PI/2;ring.renderOrder=2;const text=label(`${radius} m`);text.position.set(radius,.2,0);rings.add(ring,text);}
  scene.add(rings);
  car=new THREE.Group();
  car.add(body([[-2.4,.3],[2.25,.3],[2.35,.62],[2.1,.9],[1.15,1.02],[-2.3,1.08],[-2.42,.7]],1.86,0xb9c4cf,.4),
   body([[-2.1,1.08],[1.1,1.02],[.3,1.55],[-1.7,1.6]],1.6,0x141c26,.15),body([[-1.55,1.62],[.15,1.6],[-.05,1.7],[-1.45,1.72]],1.42,0xb9c4cf,.4));
  const sun=new THREE.DirectionalLight(0xfff1dd,2.6);sun.position.set(6,8,-7);scene.add(sun,new THREE.HemisphereLight(0x9fc4e8,0x101820,1.5));
  car.visible=false;scene.add(car);
  marker=new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(1,1,1)),new THREE.LineBasicMaterial({color:0xffffff,depthTest:false}));marker.renderOrder=2;marker.visible=false;scene.add(marker);
  const observer=new ResizeObserver(()=>resize());observer.observe(host);
  // Dragging or zooming takes the camera over instead of fighting the user.
  // A plain click inspects a spot and leaves the camera following.
  const takeOver=()=>{if(camera==='follow')onCamera('free');};
  let animation=0,previous=performance.now(),down:[number,number]|null=null;
  const draw=(now:number)=>{
   animation=requestAnimationFrame(draw);if(!width&&!resize())return;
   const step=Math.min(.25,(now-previous)/1000);previous=now;
   if(camera==='follow'&&posed){
    chaseTargets(chase,aim);eye.set(aim[0],aim[1],aim[2]);look.set(aim[3],aim[4],aim[5]);
    if(snap){lens.position.copy(eye);controls.target.copy(look);snap=false;}
    else{const amount=chaseAlpha(step,3);lens.position.lerp(eye,amount);controls.target.lerp(look,amount);}
   }
   const away=lens.position.distanceTo(controls.target);fade.value.set(away*.9+35,away+125);
   if(sweep!==null){const at=(now-sweep)/2200;reach.value=at<1?150*(1-(1-at)**2.2):1e4;if(at>=1)sweep=null;}
   controls.update();renderer.render(scene,lens);
  };
  animation=requestAnimationFrame(draw);
  const pressed=(event:PointerEvent)=>{down=[event.clientX,event.clientY];};
  const dragged=(event:PointerEvent)=>{if(event.buttons&&down&&Math.hypot(event.clientX-down[0],event.clientY-down[1])>5)takeOver();};
  const released=(event:MouseEvent)=>{
   if(!down||Math.hypot(event.clientX-down[0],event.clientY-down[1])>5||view==='scan')return;
   const area=host.getBoundingClientRect(),ray=new THREE.Raycaster();
   ray.setFromCamera(new THREE.Vector2((event.clientX-area.left)/area.width*2-1,1-(event.clientY-area.top)/area.height*2),lens);
   const {origin:o,direction:d}=ray.ray,slot=field.pick([o.x,-o.z,o.y],[d.x,-d.z,d.y]);
   if(slot<0)onPick(null,null);else onPick(field.rows.slice(slot*ROW,(slot+1)*ROW),field.layers.slice(slot*LAYERS,(slot+1)*LAYERS));
  };
  host.addEventListener('pointerdown',pressed);host.addEventListener('pointermove',dragged);host.addEventListener('wheel',takeOver,{passive:true});host.addEventListener('click',released);
  const lost=(event:Event)=>{event.preventDefault();failure='The 3D view was interrupted. It returns by itself when graphics are available again.';};
  const restored=()=>{failure='';repaint();};
  renderer.domElement.addEventListener('webglcontextlost',lost);renderer.domElement.addEventListener('webglcontextrestored',restored);
  ready=true;
  return()=>{
   cancelAnimationFrame(animation);observer.disconnect();controls.dispose();
   host.removeEventListener('pointerdown',pressed);host.removeEventListener('pointermove',dragged);host.removeEventListener('wheel',takeOver);host.removeEventListener('click',released);
   scene.traverse(thing=>{if(thing instanceof THREE.Mesh||thing instanceof THREE.Points||thing instanceof THREE.LineSegments||thing instanceof THREE.Sprite){thing.geometry.dispose();(thing.material as THREE.Material).dispose();}});
   renderer.dispose();renderer.domElement.remove();
  };
 });
</script>

<div class="canvas" bind:this={host} role="img" aria-label={`Map around the vehicle, coloured by ${legends[view as View].map(entry=>entry.name.toLowerCase()).join(', ')||'height'}`}></div>
{#if failure}<p class="failure" role="alert">{failure}</p>{/if}

<style>
 .canvas{position:absolute;inset:0;overflow:hidden;cursor:grab}
 .canvas:active{cursor:grabbing}
 .failure{position:absolute;inset:auto auto 50% 50%;transform:translate(-50%,50%);max-width:44ch;margin:0;padding:16px 20px;background:var(--surface);border-radius:8px}
</style>
