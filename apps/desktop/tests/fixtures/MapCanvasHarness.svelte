<script lang="ts">
 import {tick} from 'svelte';
 import * as THREE from 'three';
 import MapCanvas from '../../src/renderer/MapCanvas.svelte';
 import type {WireFrame} from '../../src/core';
 import {Player} from '../../src/renderer/player';
 import {createSceneWorker} from '../../src/renderer/scene';
 import type {Spot} from '../../src/renderer/views';

 let options=$state<Record<string,any>>({}),camera=$state<'follow'|'top'|'free'>('follow'),view=$state<any>('objects');
 let lens:THREE.PerspectiveCamera,picked=$state.raw<Spot|null>(null);
 const worker=createSceneWorker(scene=>player.built(scene),message=>console.error(message)),player:Player=new Player(worker.build);
 const probe:Record<string,any>=(window as any).canvasProbe={creates:0,deletes:0};
 // Observe real Three/WebGL work without replacing the renderer or controls.
 const project=THREE.PerspectiveCamera.prototype.updateProjectionMatrix;
 THREE.PerspectiveCamera.prototype.updateProjectionMatrix=function(){lens=this;return project.call(this);};
 const gl=WebGL2RenderingContext.prototype,remove=gl.deleteBuffer,create=gl.createBuffer;
 gl.createBuffer=function(){probe.creates++;return create.call(this);};
 gl.deleteBuffer=function(buffer){probe.deletes++;return remove.call(this,buffer);};
 const paint=()=>new Promise(requestAnimationFrame);
 probe.settle=async(frames=2)=>{await tick();for(let i=0;i<frames;i++)await paint();};
 probe.read=()=>({cells:player.current?.count??0,camera:lens?.position.toArray(),mode:camera,picked:picked&&{...picked},creates:probe.creates,deletes:probe.deletes});
 /** Two road cells beside a vehicle that drives along world +x. */
 const scan=(index:number):WireFrame=>{
  const rows=new Float32Array(17*3);
  rows.set([index,0,1,.1,9],0);
  for(const [i,y] of [[1,3],[2,-3]] as const)rows.set([index*.1+4.05,y+.05,-1.9,.1,9,0,1,1],i*17);
  const layers=new Float32Array(30);for(const o of [0,15])layers.set([5,-1.9,-1.9,-1.9,0],o);
  const payload=new Uint8Array(rows.byteLength+layers.byteLength);payload.set(new Uint8Array(rows.buffer));payload.set(new Uint8Array(layers.buffer),rows.byteLength);
  return {payload,metadata:{generation:1,index,dataset:'fixture',sequence:'00',pose_available:true,pose:[1,0,0,index,0,1,0,0,0,0,1,0,0,0,0,1],
   points:{offset:0,count:1,stride:68},cells:{offset:68,count:2,stride:68},physical_layers:{version:1,offset:204,count:2,stride:60}}};
 };
 /** As while a map is being built. */
 probe.present=async(index:number)=>{
  player.live(scan(index));
  while(player.current?.meta.index!==index)await paint();
  await probe.settle();return probe.read();
 };
 /** A finished recording, played by the canvas itself. */
 probe.open=(frames:number,fps:number)=>{
  const seen:number[]=[];player.onShow=scene=>seen.push(scene.meta.index);player.fps=fps;
  player.open({frames,read:async index=>scan(index)});
  return new Promise<{seen:number[];steps:number[]}>(done=>{
   const steps:number[]=[];let last=lens.position.x;
   const watch=()=>{steps.push(lens.position.x-last);last=lens.position.x;if(seen.length<frames)requestAnimationFrame(watch);else done({seen,steps});};
   requestAnimationFrame(watch);
  });
 };
 probe.clear=async()=>{player.close();await probe.settle();return probe.read();};
 probe.set=async(next:Record<string,any>)=>{camera=next.camera??camera;view=next.view??view;options={...options,...next};await probe.settle();return probe.read();};
 /** Page position of a world point, to click it. */
 probe.at=(x:number,y:number,z:number)=>{const p=new THREE.Vector3(x,z,-y).project(lens);return [(p.x+1)/2*innerWidth,(1-p.y)/2*innerHeight];};
</script>
<MapCanvas {player} {view} {camera} selected={picked} outlines={options.outlines??false} rings={options.rings??false} onCamera={value=>camera=value} onPick={spot=>picked=spot}/>
<style>:global(body){--surface:#111}</style>
