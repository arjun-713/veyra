import assert from 'node:assert/strict';
import {describe,test} from 'node:test';
import {CellField,LAYERS,ROW,createPicture} from '../src/renderer/cell-field.ts';
import {Player} from '../src/renderer/player.ts';
import {SceneBuilder,type Job} from '../src/renderer/scene.ts';

/** Scan i sees three road cells the vehicle is passing and one car. */
function scan(index:number){
 const count=4,rows=new Float32Array(count*ROW),layers=new Float32Array(count*LAYERS);
 for(let i=0;i<count;i++){rows.set([index*.4+i*.8+.2,i===3?2.2:.2,0,.4,i===3?1:9,0,1,1],i*ROW);layers.set([5,0,0,0,0],i*LAYERS);}
 const payload=new Uint8Array(rows.byteLength+layers.byteLength);payload.set(new Uint8Array(rows.buffer));payload.set(new Uint8Array(layers.buffer),rows.byteLength);
 return {payload,metadata:{generation:1,index,dataset:'d',sequence:'s',pose:null,points:{offset:0,count:0,stride:68},cells:{offset:0,count,stride:68},physical_layers:{offset:rows.byteLength,count,stride:60}}};
}
const settle=()=>new Promise(done=>setTimeout(done,2));
const cells=(player:Player)=>{const {picture,count}=player.current!;return Array.from({length:count},(_,i)=>[...picture.place.subarray(i*4,i*4+4)].map(v=>v.toFixed(2)).join()).sort();};
/** A player with an inline worker and a clock that only moves when told. */
function stage(frames=60,window=40){
 const builder=new SceneBuilder(new CellField(2000)),shown:number[]=[],reads:number[]=[];let now=0;
 const player:Player=new Player((job:Job)=>{const scene=builder.run(job);if(scene)queueMicrotask(()=>player.built(scene));},()=>createPicture(2000,1));
 player.window=window;player.onShow=scene=>shown.push(scene.meta.index);
 const refresh=async(times:number,ms=1000/60)=>{for(let i=0;i<times;i++){now+=ms;player.tick(now);await settle();}};
 const open=()=>player.open({frames,read:async index=>{reads.push(index);return scan(index);}});
 return {player,shown,reads,refresh,open};
}

describe('playing a finished map', () => {
 test('shows every scan once, in order, at the chosen rate, and loops',async()=>{
  const {player,shown,refresh,open}=stage(20);open();player.fps=30;
  await refresh(100);
  assert.deepEqual(shown,shown.map((_,i)=>i%20));
  assert.ok(Math.abs(shown.length-50)<=3,`${shown.length} scans in 100 refreshes at 60 Hz`);
 });
 test('a covered window pauses the map instead of losing scans',async()=>{
  const {shown,refresh,open}=stage(60);open();
  await refresh(10);await refresh(1,5000);await refresh(10);
  assert.deepEqual(shown,shown.map((_,i)=>i));
  assert.ok(shown.length<15,'and does not rush to catch up');
 });
 test('a jump shows the same map as having driven there',async()=>{
  const driven=stage();driven.open();driven.player.fps=60;
  for(let i=0;i<200&&driven.player.current?.meta.index!==45;i++)await driven.refresh(1);
  const jumped=stage();jumped.open();await jumped.refresh(3);
  jumped.player.playing=false;jumped.player.seek(45);
  for(let i=0;i<20;i++)await jumped.refresh(1);
  assert.equal(jumped.player.current!.meta.index,45);
  assert.deepEqual(cells(jumped.player),cells(driven.player));
 });
 test('dragging the timeline ends on the newest place, whatever was asked before',async()=>{
  const {player,shown,refresh,open}=stage();open();await refresh(3);player.playing=false;
  for(let index=10;index<=50;index+=2){player.seek(index);await refresh(1);}
  await refresh(30);
  assert.equal(shown.at(-1),50);assert.equal(player.position,50);
  assert.ok(new Set(shown).size>5,'places on the way were shown too');
 });
 test('stepping forward uses the scan that is already drawn, back works too',async()=>{
  const {player,shown,refresh,open}=stage();open();await refresh(20);player.playing=false;await refresh(5);
  const at=player.position;player.seek(at+1);await refresh(1);assert.equal(shown.at(-1),at+1);
  player.seek(at);await refresh(20);assert.equal(shown.at(-1),at);
  const paused=shown.length;await refresh(20);assert.equal(shown.length,paused,'paused stays paused');
 });
 test('opening another map leaves nothing of the old one',async()=>{
  const {player,shown,refresh,open}=stage();open();await refresh(9);player.close();
  assert.equal(player.current,null);shown.length=0;await refresh(5);assert.deepEqual(shown,[]);
  player.live(scan(4) as any);await settle();await refresh(1);
  assert.deepEqual(shown,[4]);assert.equal(player.current!.count,4,'only the new scan');
  open();await refresh(40);assert.deepEqual(shown.slice(1),shown.slice(1).map((_,i)=>i));
 });
 test('every picture has room for a whole scan',()=>{
  const sizes=new Set<number>();
  const player=new Player(job=>{if(job.into)sizes.add(job.into.spots.length);});
  for(let i=0;i<4;i++)player.live(scan(i) as any);
  assert.deepEqual([...sizes],[300_000]);
 });
 test('an unreadable scan stops playback and is reported once',async()=>{
  const {player,refresh}=stage();const errors:unknown[]=[];player.onError=error=>errors.push(error);
  player.open({frames:9,read:async index=>{if(index===4)throw new Error('gone');return scan(index) as any;}});
  await refresh(40);assert.equal(errors.length,1);assert.equal(player.playing,false);
 });
});
