import assert from 'node:assert/strict';
import {describe,test} from 'node:test';
import {CellField,LAYERS,ROW,STEP_M,column,createPicture,drivability,levelOf,pick,unpack} from '../src/renderer/cell-field.ts';
import {ShadeGrid,SUN} from '../src/renderer/shade.ts';
import {describeCell,frameTiming,legendShares,legends,objectGroups,palette,policies,views} from '../src/renderer/views.ts';
import {policies as runtimePolicies} from '../src/core.ts';

const row=(x:number,y:number,size:number,label=9,evidence=1)=>{const cell=new Float32Array(ROW);cell.set([x,y,0,size,label,0,1,evidence]);cell[9]=.9;cell[13]=4;return cell;};
const ground=(z=0)=>{const layers=new Float32Array(LAYERS);layers.set([5,z,z,z,0]);return layers;};
const standing=(top:number,z=0)=>{const layers=ground(z);layers.set([3,top/2,z+.2,z+top,0],5);return layers;};
const join=(...parts:Float32Array[])=>{const all=new Float32Array(parts.reduce((sum,part)=>sum+part.length,0));let at=0;for(const part of parts){all.set(part,at);at+=part.length;}return all;};
const meta=(index:number,extra={})=>({dataset:'generic',sequence:'s',generation:1,index,...extra});

describe('accumulated map', () => {
 test('keeps static cells from earlier scans and only the newest vehicles',()=>{
  const field=new CellField(100);
  field.push(meta(0),join(row(1,1,.1),row(5,5,.1,1)),join(ground(),standing(1.5)));
  field.push(meta(1),row(2,2,.1),ground());
  assert.equal(field.count,2,'the car of scan 0 has gone, its road has not');
  assert.ok([...Array(field.count).keys()].every(i=>field.kind[i*4]===9));
 });
 test('a cell seen twice is stored once, with its newest value',()=>{
  const field=new CellField(100);
  field.push(meta(0),row(1.05,1.05,.1,9,1),ground());field.push(meta(1),row(1.05,1.05,.1,9,-1),ground());
  assert.equal(field.count,1);assert.equal(unpack(field.kind[1]).drivable,1);
 });
 test('a split or merged cell replaces its parent or children',()=>{
  const field=new CellField(100);
  field.push(meta(0),row(.2,.2,.4),ground());
  field.push(meta(1),row(.05,.05,.1),ground());
  assert.equal(field.count,1);assert.ok(Math.abs(field.place[3]-.1)<1e-6);
  field.push(meta(2),row(.2,.2,.4),ground());
  assert.equal(field.count,1);assert.ok(Math.abs(field.place[3]-.4)<1e-6);
 });
 test('old cells leave, and rewinding or changing scene starts over',()=>{
  const field=new CellField(100,3);
  field.push(meta(0),row(1,1,.1),ground());field.push(meta(4),row(2,2,.1),ground());
  assert.equal(field.count,1);
  field.push(meta(2),row(3,3,.1),ground());assert.equal(field.count,1);
  field.push(meta(3),row(4,4,.1),ground());assert.equal(field.count,2);
  field.push(meta(4,{sequence:'other'}),row(5,5,.1),ground());assert.equal(field.count,1);
  assert.equal(field.push(meta(4,{sequence:'other'}),row(6,6,.1),ground()),false,'the same frame is not applied twice');
 });
 test('when full, the oldest cells make room for the road ahead',()=>{
  const field=new CellField(4),at=()=>Array.from({length:field.count},(_,i)=>Math.floor(field.place[i*4])).sort();
  for(const [index,places] of [[0,[1,2]],[1,[3,4]],[2,[5]]] as const)field.push(meta(index),join(...places.map(x=>row(x+.05,.05,.1))),join(...places.map(()=>ground())));
  assert.deepEqual(at(),[3,4,5]);
  field.push(meta(3),join(...[6,7,8,9,10].map(x=>row(x+.05,.05,.1))),join(...[6,7,8,9,10].map(()=>ground())));
  assert.equal(field.count,4,'one scan larger than the store still fits it');
 });
 test('matches a plain dictionary over many random scans',()=>{
  let seed=7;const random=()=>(seed=Math.imul(seed^seed>>>15,0x2c1b3c6d)+0x9e3779b9|0,(seed>>>0)/2**32);
  const field=new CellField(4000,5),plain=new Map<string,number>(),sizes=[.05,.1,.2,.4];
  for(let index=0;index<60;index++){
   const cells=Array.from({length:150},()=>{const size=sizes[Math.floor(random()*4)];return {size,ix:Math.floor((random()*6-3)/size),iy:Math.floor((random()*6-3)/size)};});
   field.push(meta(index),join(...cells.map(c=>row((c.ix+.5)*c.size,(c.iy+.5)*c.size,c.size))),join(...cells.map(()=>ground())));
   for(const [key,seen] of plain)if(index-seen>5)plain.delete(key);
   for(const c of cells){
    const own=`${c.size} ${c.ix} ${c.iy}`;
    if(!plain.has(own))for(const key of [...plain.keys()]){
     const [size,ix,iy]=key.split(' ').map(Number),ratio=size/c.size;
     const overlaps=ratio>1?Math.floor(c.ix/ratio)===ix&&Math.floor(c.iy/ratio)===iy:Math.floor(ix*ratio)===c.ix&&Math.floor(iy*ratio)===c.iy;
     if(overlaps)plain.delete(key);
    }
    plain.set(own,index);
   }
   const mine=Array.from({length:field.count},(_,i)=>{const size=sizes[levelOf(field.place[i*4+3])];return `${size} ${Math.floor(field.place[i*4]/size)} ${Math.floor(-field.place[i*4+2]/size)}`;});
   assert.deepEqual(mine.sort(),[...plain.keys()].sort(),`scan ${index}`);
  }
 });
 test('a click finds the nearest cell along the ray',()=>{
  const field=new CellField(10);
  field.push(meta(0),join(row(5.05,.05,.1),row(9.05,.05,.1,13)),join(standing(2),standing(3)));
  const hit=pick(field,field.count,[0,1,-.05],[1,0,0]);
  assert.equal(field.kind[hit*4],9);
  assert.equal(pick(field,field.count,[0,1,-.05],[-1,0,0]),-1);
 });
 test('structure overhead is not drawn as a wall',()=>{
  const layers=ground();layers.set([9,4,3.5,4.5,0],10);
  assert.deepEqual(column(0,layers),{base:0,height:0});
 });
});

describe('what the views claim', () => {
 test('nothing standing on the ground is ever shown as drivable',()=>{
  assert.equal(drivability(1,0),0);
  assert.equal(drivability(1,STEP_M+.01),1,'ground returns must not outvote an obstacle');
  assert.equal(drivability(0,1),1);assert.equal(drivability(-1,0),1);
  assert.equal(drivability(0,0),2,'no evidence is unknown, not drivable');
  const field=new CellField(10);
  field.push(meta(0),join(row(1,1,.1),row(2,2,.1,1),row(3,3,.1,9,0),row(4,4,.1,9,-1)),join(ground(),standing(1.5),ground(),ground()));
  field.finish(0,0,true);
  assert.deepEqual(legendShares('drivable',field.tally,field.count),[.25,.5,.25]);
  const car=[0,1,2,3].find(slot=>field.kind[slot*4]===1)!;
  const spot=describeCell(field,car,null);
  assert.equal(spot.title,'Car');assert.deepEqual(spot.facts[0],['Drivable','No']);
  assert.deepEqual(spot.facts.at(-1),['Label confidence','90%']);
 });
 test('every class and every cell size has one legend entry',()=>{
  const listed=objectGroups.flatMap(group=>group.classes);
  assert.deepEqual([...listed].sort((a,b)=>a-b),Array.from({length:20},(_,i)=>i));
  [.05,.1,.2,.4].forEach((size,i)=>assert.equal(levelOf(size),i));
  assert.equal(palette('objects').length,20);
  const field=new CellField(2);field.push(meta(0),row(0,0,.1,250),ground());
  assert.equal(field.kind[0],0,'a class nobody defined is Unknown');
 });
 test('views and policies are the ones the runtime has',()=>{
  assert.deepEqual(Object.keys(legends).sort(),views.map(view=>view.id).sort());
  assert.deepEqual(policies.map(policy=>policy.id).sort(),[...runtimePolicies].sort());
 });
 test('a frame time is the whole pipeline, and absent when unrecorded',()=>{
  const timing=frameTiming({perception_timings_ms:{semantic:50,ground:10,terrain:5,temporal:1,total:70},map_update_ms:12})!;
  assert.equal(timing.totalMs,82);assert.equal(timing.stages.length,5);
  assert.equal(frameTiming(null),null);assert.equal(frameTiming({perception_timings_ms:{total:3}}),null);
 });
});

describe('shading', () => {
 test('open ground is fully lit and ground behind a wall is not',()=>{
  const shade=new ShadeGrid();shade.begin(0,0);
  assert.equal(shade.light(5,5,0),1);
  shade.raise(SUN.x*1.5,SUN.y*1.5,4);
  assert.ok(shade.light(0,0,0)<.6);
  assert.equal(shade.light(-20,-20,0),1);
  assert.equal(shade.light(9999,0,0),1,'outside the grid stays lit');
 });
});
