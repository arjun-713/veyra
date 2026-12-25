<script lang="ts">
 import {onMount,untrack} from 'svelte';
 import * as THREE from 'three';
 import {OrbitControls} from 'three/examples/jsm/controls/OrbitControls.js';
 import {CAPACITY,MAX_POINTS,createPicture,pick} from './cell-field';
 import {describeCell,heightColors,legends,palette,type Spot,type View} from './views';
 import {drawableSize} from './viewport';
 import {createChaseState,observePose,chaseTargets,chaseAlpha} from './chase-camera';
 import type {Player} from './player';
 import type {Scene} from './scene';

 export type Camera='follow'|'top'|'free';
 let {player,view='objects',camera='follow',selected=null,inset=0,outlines=false,rings=false,sharpness=2,onCamera=()=>{},onPick=()=>{}}=$props<{
  player:Player;view:View;camera:Camera;selected:Spot|null;
  /** Width in pixels covered by a panel on the right; the scene centres in the rest. */
  inset?:number;
  outlines?:boolean;rings?:boolean;
  /** Most screen pixels drawn per page pixel. */
  sharpness?:number;
  onCamera?:(value:Camera)=>void;onPick?:(spot:Spot|null)=>void;
 }>();
 const NIGHT=0x080c12;
 let host:HTMLDivElement,failure=$state(''),ready=$state(false);
 let renderer:THREE.WebGLRenderer,lens:THREE.PerspectiveCamera,controls:OrbitControls;
 let tiles:THREE.InstancedBufferGeometry,tileMesh:THREE.Mesh,scan:THREE.Points,circles:THREE.Group,car:THREE.Group,sweep:number|null=null,marker:THREE.LineSegments;
 let shown:Scene|null=null,shownAt=0;
 // Where the vehicle is drawn: gliding from the last scan's pose to this one's.
 const chase=createChaseState(),from={x:0,y:0,z:0,hx:1,hy:0},at={...from},rig=createChaseState(),aim=new Float64Array(6);
 let glideStart=0,glideFor=0,snap=true,posed=false,width=0,height=0,awakeUntil=0;
 // LiDAR height above the road, used to seat the vehicle and the height scale.
 const SENSOR_ABOVE_ROAD_M=1.9;
 /** Keep drawing for a while; a still picture is not drawn again. */
 const wake=(ms=400)=>{awakeUntil=Math.max(awakeUntil,performance.now()+ms);};

 // Each block is lit by a low sun and an open sky, darkens towards its foot
 // and fades into the night with distance. `aKind` holds the class, the packed
 // drivability, movement and size, and the light reaching the cell.
 const ramp=`uniform vec3 uHeights[3];uniform float uRoad;
vec3 heightColor(float y){float t=clamp((y-uRoad)/3.,-1.,1.);return t<0.?mix(uHeights[1],uHeights[0],-t):mix(uHeights[1],uHeights[2],t);}`;
 const vertex=`attribute vec4 aPlace;attribute float aTall;attribute vec4 aKind;
uniform vec3 uCar;uniform float uSweep,uSwell;uniform int uView;uniform vec3 uPalette[20];
varying vec3 vPaint;varying float vFar;varying float vRise;varying float vLit;varying vec2 vTile;varying float vTop;
${ramp}
void main(){float away=distance(aPlace.xz,uCar.xz),shown=smoothstep(0.,14.,uSweep-away);
float flatTile=step(aTall,.02),wide=aPlace.w*mix(uSwell<1.01?uSwell:.94,uSwell,flatTile),light=aKind.z/255.;
float tall=max(aTall*shown*shown*(3.-2.*shown),.02);
vec3 at=vec3(position.x*wide+aPlace.x,(position.y+.5)*tall+aPlace.y,position.z*wide+aPlace.z);
float face=normal.y>.5?1.:normal.x>.5?.74:normal.z<-.5?.62:.4;
vTop=step(.5,normal.y);vTile=position.xz;vRise=(position.y+.5)*tall;
vLit=mix(mix(.75,1.,light),light,vTop)*face;
int state=int(aKind.y+.5);
vec3 paint=uView==4?heightColor(aPlace.y+aTall):uPalette[uView==0?int(aKind.x+.5):uView==1?state&3:uView==2?(state>>2)&3:(state>>4)&3];
float pool=mix(1.22,.7,smoothstep(6.,75.,away)),edge=smoothstep(0.,3.,uSweep-away)*(1.-smoothstep(3.,16.,uSweep-away));
vPaint=paint*pool+vec3(.18,.85,.95)*edge*.55;
if(shown<=0.)at=vec3(0.,-1e5,0.);
vec4 seen=modelViewMatrix*vec4(at,1.);vFar=-seen.z;gl_Position=projectionMatrix*seen;}`;
 // Outlines mark each cell's true edge, and fade where cells get too small to tell apart.
 const fragment=`varying vec3 vPaint;varying float vFar;varying float vRise;varying float vLit;varying vec2 vTile;varying float vTop;uniform vec3 uNight;uniform vec2 uFade;uniform float uOutline;
void main(){float foot=mix(mix(.5,1.,smoothstep(0.,1.6,vRise)),1.,vTop);
vec3 lit=vPaint*(vec3(.24,.28,.36)+vec3(.84,.79,.70)*vLit)*foot;
vec2 span=fwidth(vTile),near=(.5-abs(vTile))/max(span,vec2(1e-5));
float line=(1.-smoothstep(.4,1.5,min(near.x,near.y)))*(1.-smoothstep(.12,.4,max(span.x,span.y)))*vTop*uOutline;
lit=mix(lit,lit*.6+vec3(.36,.44,.5),line*.7);
gl_FragColor=vec4(mix(lit,uNight,smoothstep(uFade.x,uFade.y,vFar)),1.);}`;
 const vector=(c:readonly number[])=>new THREE.Vector3(c[0],c[1],c[2]);
 const fade={value:new THREE.Vector2(90,190)},vehicle={value:new THREE.Vector3()},reach={value:1e4},swell={value:1},outline={value:0};
 const mode={value:0},colors={value:Array.from({length:20},()=>new THREE.Vector3())},heights={value:heightColors.map(vector)},road={value:0};
 const MODES:Record<View,number>={objects:0,drivable:1,moving:2,detail:3,height:4,scan:4};

 function resize():boolean{
  const size=drawableSize(host.clientWidth,host.clientHeight);if(!size)return false;
  if(size.width===width&&size.height===height)return true;
  ({width,height}=size);renderer.setSize(width,height);lens.aspect=width/height;lens.setViewOffset(width,height,width>820?inset/2:0,0,width,height);wake();return true;
 }
 function dress():void{
  if(!ready)return;
  mode.value=MODES[view as View];
  if(mode.value<4)palette(view).forEach((color,i)=>colors.value[i].set(color[0],color[1],color[2]));
  tileMesh.visible=view!=='scan';scan.visible=view==='scan';circles.visible=rings&&posed;
  outline.value=outlines?1:0;
  // Neighbouring scan lines close up into a road surface. Never where that
  // would misstate the map: how big a cell is, or which ground was seen.
  swell.value=outlines?1:view==='detail'||view==='drivable'?.94:1.9;
  wake();
 }
 /** Hand over whole arrays: the worker filled them, the driver copies them. */
 function upload(owner:THREE.BufferGeometry,name:string,array:THREE.TypedArray,used:number):void{
  const attribute=owner.getAttribute(name) as THREE.BufferAttribute;
  attribute.array=array;attribute.clearUpdateRanges();
  if(used){attribute.addUpdateRange(0,used);attribute.needsUpdate=true;}
 }
 function glide(now:number):void{
  const t=glideFor?Math.min(1,(now-glideStart)/glideFor):1;
  for(const key of ['x','y','z','hx','hy'] as const)at[key]=from[key]+(chase[key]-from[key])*t;
 }
 function show(scene:Scene,now:number):void{
  const {picture,count,spots,meta}=scene,before=shown;
  // Finish the last stretch first, or every scan would cost one still refresh.
  const drawn={...at};glide(now);
  upload(tiles,'aPlace',picture.place,count*4);upload(tiles,'aTall',picture.tall,count);upload(tiles,'aKind',picture.kind,count*4);
  upload(scan.geometry,'position',picture.spots,spots*3);
  tiles.instanceCount=count;scan.geometry.setDrawRange(0,spots);
  if(meta.pose?.length===16){
   const jumped=observePose(chase,meta.generation,meta.index,meta.pose)||!before||Math.abs(meta.index-before.meta.index)>1;
   if(jumped)snap=true;
   if(!posed&&!matchMedia('(prefers-reduced-motion: reduce)').matches)sweep=now;
   posed=true;
   Object.assign(from,jumped?chase:at);Object.assign(at,drawn);glideStart=now;
   glideFor=jumped?0:player.playing?1000/player.fps:Math.min(600,now-shownAt);
  }
  shown=scene;shownAt=now;circles.visible=rings&&posed;
  wake(glideFor+1200);
 }
 function clear():void{
  shown=null;posed=false;snap=true;tiles.instanceCount=0;scan.geometry.setDrawRange(0,0);car.visible=circles.visible=false;wake();
 }
 /** Move the vehicle, and the camera with it, to where it is right now. */
 function move(now:number,step:number):void{
  const x=at.x,y=at.y;glide(now);
  road.value=at.z-SENSOR_ABOVE_ROAD_M;
  for(const thing of [car,circles]){thing.position.set(at.x,road.value+.04,-at.y);thing.rotation.y=Math.atan2(at.hy,at.hx);}
  car.visible=true;vehicle.value.copy(car.position);
  if(camera==='follow'){
   // The camera is fixed to the vehicle; only its turning and climbing ease.
   const ease=snap?1:chaseAlpha(step,Math.max(2.5,player.fps/8));
   rig.x=at.x;rig.y=at.y;rig.z+=(at.z-rig.z)*ease;rig.hx+=(at.hx-rig.hx)*ease;rig.hy+=(at.hy-rig.hy)*ease;
   const length=Math.hypot(rig.hx,rig.hy)||1;rig.hx/=length;rig.hy/=length;
   chaseTargets(rig,aim);lens.position.set(aim[0],aim[1],aim[2]);controls.target.set(aim[3],aim[4],aim[5]);snap=false;
  }else if(snap)frameUp();
  else if(camera==='top'){const dx=at.x-x,dz=y-at.y;lens.position.x+=dx;lens.position.z+=dz;controls.target.x+=dx;controls.target.z+=dz;}
 }
 function frameUp():void{
  if(!posed)return;
  if(camera==='top'){controls.target.set(at.x,road.value,-at.y);lens.position.set(at.x,road.value+120,-at.y+.01);}
  else{Object.assign(rig,at);chaseTargets(rig,aim);lens.position.set(aim[0],aim[1],aim[2]);controls.target.set(aim[3],aim[4],aim[5]);}
  snap=false;
 }
 $effect(()=>{view;outlines;rings;ready;untrack(dress);});
 $effect(()=>{camera;ready;untrack(()=>{if(ready&&camera!=='free')snap=true;wake();});});
 $effect(()=>{const ratio=Math.min(devicePixelRatio,sharpness);if(ready){renderer.setPixelRatio(ratio);(scan.material as THREE.ShaderMaterial).uniforms.uSize.value=1.7*ratio;untrack(wake);}});
 $effect(()=>{
  const spot=selected;if(!ready)return;
  marker.visible=!!spot;untrack(wake);if(!spot)return;
  const size=Math.max(spot.size,.05)*1.02,high=Math.max(spot.height,.1)+.1;
  marker.scale.set(size,high,size);marker.position.set(spot.x,spot.base+high/2-.05,spot.z);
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
  renderer.outputColorSpace=THREE.LinearSRGBColorSpace;renderer.setPixelRatio(Math.min(devicePixelRatio,untrack(()=>sharpness)));
  const scene=new THREE.Scene();scene.background=new THREE.Color(NIGHT);
  lens=new THREE.PerspectiveCamera(46,1,.3,900);
  resize();host.appendChild(renderer.domElement);
  controls=new OrbitControls(lens,renderer.domElement);controls.enableDamping=true;controls.maxPolarAngle=Math.PI/2-.03;controls.maxDistance=260;controls.minDistance=3;
  const box=new THREE.BoxGeometry(1,1,1);
  // Nobody sees a block from below: leave out that face.
  tiles=new THREE.InstancedBufferGeometry();tiles.setIndex([...box.index!.array].filter((_,i)=>i<18||i>=24));tiles.setAttribute('position',box.getAttribute('position'));tiles.setAttribute('normal',box.getAttribute('normal'));
  const dynamic=<T extends THREE.BufferAttribute>(attribute:T)=>attribute.setUsage(THREE.DynamicDrawUsage) as T;
  const blank=createPicture(CAPACITY,MAX_POINTS);
  tiles.setAttribute('aPlace',dynamic(new THREE.InstancedBufferAttribute(blank.place,4)));tiles.setAttribute('aTall',dynamic(new THREE.InstancedBufferAttribute(blank.tall,1)));tiles.setAttribute('aKind',dynamic(new THREE.InstancedBufferAttribute(blank.kind,4)));
  tiles.instanceCount=0;
  const material=new THREE.ShaderMaterial({vertexShader:vertex,fragmentShader:fragment,uniforms:{uNight:{value:new THREE.Color(NIGHT)},uFade:fade,uCar:vehicle,uSweep:reach,uSwell:swell,uOutline:outline,uView:mode,uPalette:colors,uHeights:heights,uRoad:road}});
  tileMesh=new THREE.Mesh(tiles,material);tileMesh.frustumCulled=false;scene.add(tileMesh);
  const cloud=new THREE.BufferGeometry();cloud.setAttribute('position',dynamic(new THREE.BufferAttribute(blank.spots,3)));cloud.setDrawRange(0,0);
  scan=new THREE.Points(cloud,new THREE.ShaderMaterial({uniforms:{uHeights:heights,uRoad:road,uSize:{value:1.7*renderer.getPixelRatio()}},
   vertexShader:`uniform float uSize;varying vec3 vPaint;${ramp}\nvoid main(){vPaint=min(heightColor(position.y)*1.3,vec3(1.));gl_PointSize=uSize;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
   fragmentShader:'varying vec3 vPaint;void main(){gl_FragColor=vec4(vPaint,1.);}'}));
  scan.frustumCulled=false;cloud.boundingSphere=new THREE.Sphere();scene.add(scan);
  // Where the cell size changes with distance: 10, 30 and 60 m, 100 m edge.
  circles=new THREE.Group();
  for(const radius of [10,30,60,100]){const ring=new THREE.Mesh(new THREE.RingGeometry(radius*.9985,radius*1.0015,200),new THREE.MeshBasicMaterial({color:0xd9f8ff,transparent:true,opacity:.45,side:THREE.DoubleSide,depthTest:false}));ring.rotation.x=-Math.PI/2;ring.renderOrder=2;const text=label(`${radius} m`);text.position.set(radius,.2,0);circles.add(ring,text);}
  scene.add(circles);circles.visible=false;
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
   const next=player.tick(now);
   if(next)show(next,now);else if(!player.current&&shown)clear();
   if(sweep!==null)wake();
   if(posed&&now<awakeUntil)move(now,step);
   if(controls.update())wake();
   if(now>=awakeUntil)return;
   const away=lens.position.distanceTo(controls.target);fade.value.set(away*.9+35,away+125);
   if(sweep!==null){const part=(now-sweep)/2200;reach.value=part<1?150*(1-(1-part)**2.2):1e4;if(part>=1)sweep=null;}
   renderer.render(scene,lens);
  };
  animation=requestAnimationFrame(draw);
  const pressed=(event:PointerEvent)=>{down=[event.clientX,event.clientY];};
  const dragged=(event:PointerEvent)=>{if(event.buttons&&down&&Math.hypot(event.clientX-down[0],event.clientY-down[1])>5)takeOver();};
  const released=(event:MouseEvent)=>{
   if(!down||Math.hypot(event.clientX-down[0],event.clientY-down[1])>5||view==='scan')return;
   const area=host.getBoundingClientRect(),ray=new THREE.Raycaster();
   ray.setFromCamera(new THREE.Vector2((event.clientX-area.left)/area.width*2-1,1-(event.clientY-area.top)/area.height*2),lens);
   const {origin,direction}=ray.ray,scene=player.current;if(!scene)return;
   const slot=pick(scene.picture,scene.count,origin.toArray(),direction.toArray());
   onPick(slot<0?null:describeCell(scene.picture,slot,scene.meta.pose??null));
  };
  host.addEventListener('pointerdown',pressed);host.addEventListener('pointermove',dragged);host.addEventListener('wheel',takeOver,{passive:true});host.addEventListener('click',released);
  const lost=(event:Event)=>{event.preventDefault();failure='The 3D view was interrupted. It returns by itself when graphics are available again.';};
  const restored=()=>{failure='';wake();};
  renderer.domElement.addEventListener('webglcontextlost',lost);renderer.domElement.addEventListener('webglcontextrestored',restored);
  ready=true;
  // Coming back from another screen: the map is where it was left.
  if(player.current)show(player.current,performance.now());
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
