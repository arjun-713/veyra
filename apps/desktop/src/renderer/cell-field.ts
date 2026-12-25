// The map as the viewer draws it. Each frame carries the cells its scan
// touched; this keeps the recent ones so the picture is a continuous map and
// not one scan's rings. Display only: nothing here feeds back into the mapper.
import type {Json} from '../core.ts';

export const ROW=17, LAYERS=15;
export const BASE_CELL_M=.05;
const LEVELS=4, OFFSET=2**20, SPAN=2**21;

/** Cars, cyclists and people move, so only the newest scan places them. */
export const isMover=(id:number)=>id>=1&&id<=8;

const key=(level:number,ix:number,iy:number)=>((ix+OFFSET)*SPAN+(iy+OFFSET))*LEVELS+level;

export interface Column {base:number;height:number}

/** What to draw for a cell: a column where something stands on the ground, a
 * thin tile where there is only ground. Overhead structure is not a wall. */
export function column(z:number,layers:ArrayLike<number>|null,at=0):Column {
 if(!layers)return {base:z,height:0};
 const ground=layers[at]>0,obstacle=layers[at+5]>0;
 if(obstacle){
  const base=ground?Math.min(layers[at+1],layers[at+7]):layers[at+7];
  return {base,height:Math.max(0,layers[at+8]-base)};
 }
 return {base:ground?layers[at+1]:z,height:0};
}

export class CellField {
 readonly capacity:number;
 /** Scans a cell stays on screen after it was last seen. */
 window:number;
 readonly rows:Float32Array;
 readonly layers:Float32Array;
 count=0;
 private readonly keys:Float64Array;
 private readonly seen:Int32Array;
 private readonly slots=new Map<number,number>();
 private generation=-1;
 private index=-1;
 private source='';

 constructor(capacity=260_000,window=40){
  this.capacity=capacity;this.window=window;
  this.rows=new Float32Array(capacity*ROW);this.layers=new Float32Array(capacity*LAYERS);
  this.keys=new Float64Array(capacity);this.seen=new Int32Array(capacity);
 }

 clear():void{this.slots.clear();this.count=0;this.generation=-1;this.index=-1;this.source='';}

 /** Returns false when the frame was already applied. */
 push(meta:Json,rows:Float32Array,layers:Float32Array|null):boolean{
  const source=`${meta.dataset}|${meta.sequence}`;
  if(meta.generation===this.generation&&meta.index===this.index&&source===this.source)return false;
  // Another recording, a loop or a backwards seek starts a new picture. So
  // does sensor-frame data, whose cells do not share a world position.
  if(source!==this.source||meta.index<this.index||meta.pose_available===false)this.clear();
  this.source=source;this.generation=meta.generation;this.index=meta.index;
  for(let slot=this.count-1;slot>=0;slot--)
   if(isMover(this.rows[slot*ROW+4])||meta.index-this.seen[slot]>this.window)this.remove(slot);
  const total=Math.floor(rows.length/ROW);
  for(let i=0;i<total;i++)this.place(rows,layers,i,meta.index);
  return true;
 }

 private place(rows:Float32Array,layers:Float32Array|null,i:number,index:number):void{
  const o=i*ROW,size=rows[o+3];
  if(!(size>0))return;
  const level=Math.max(0,Math.min(LEVELS-1,Math.round(Math.log2(size/BASE_CELL_M))));
  const ix=Math.floor(rows[o]/size),iy=Math.floor(rows[o+1]/size);
  if(Math.abs(ix)>=OFFSET||Math.abs(iy)>=OFFSET)return;
  const id=key(level,ix,iy);
  let slot=this.slots.get(id);
  if(slot===undefined){
   this.dropOverlaps(level,ix,iy);
   if(this.count===this.capacity)return;
   slot=this.count++;this.slots.set(id,slot);this.keys[slot]=id;
  }
  this.rows.set(rows.subarray(o,o+ROW),slot*ROW);
  if(layers)this.layers.set(layers.subarray(i*LAYERS,(i+1)*LAYERS),slot*LAYERS);
  else this.layers.fill(0,slot*LAYERS,(slot+1)*LAYERS);
  this.seen[slot]=index;
 }

 /** The mapper never holds a cell and its parent; neither may the picture
  * after the mapper split or merged between two scans. */
 private dropOverlaps(level:number,ix:number,iy:number):void{
  for(let up=level+1;up<LEVELS;up++){
   const scale=2**(up-level);
   this.dropKey(key(up,Math.floor(ix/scale),Math.floor(iy/scale)));
  }
  for(let down=level-1;down>=0;down--){
   const scale=2**(level-down);
   for(let dx=0;dx<scale;dx++)for(let dy=0;dy<scale;dy++)this.dropKey(key(down,ix*scale+dx,iy*scale+dy));
  }
 }
 private dropKey(id:number):void{const slot=this.slots.get(id);if(slot!==undefined)this.remove(slot);}
 private remove(slot:number):void{
  this.slots.delete(this.keys[slot]);
  const last=--this.count;
  if(slot===last)return;
  this.rows.copyWithin(slot*ROW,last*ROW,(last+1)*ROW);
  this.layers.copyWithin(slot*LAYERS,last*LAYERS,(last+1)*LAYERS);
  this.keys[slot]=this.keys[last];this.seen[slot]=this.seen[last];
  this.slots.set(this.keys[slot],slot);
 }

 /** Nearest cell hit by a ray in world coordinates, or -1. */
 pick(origin:ArrayLike<number>,direction:ArrayLike<number>):number{
  let best=-1,nearest=Infinity;
  for(let slot=0;slot<this.count;slot++){
   const o=slot*ROW,half=this.rows[o+3]/2,{base,height}=column(this.rows[o+2],this.layers,slot*LAYERS);
   const low=[this.rows[o]-half,this.rows[o+1]-half,base-.03],high=[this.rows[o]+half,this.rows[o+1]+half,base+Math.max(height,.03)];
   let enter=0,leave=nearest;
   for(let axis=0;axis<3&&enter<=leave;axis++){
    const inverse=1/direction[axis];
    const a=(low[axis]-origin[axis])*inverse,b=(high[axis]-origin[axis])*inverse;
    enter=Math.max(enter,Math.min(a,b));leave=Math.min(leave,Math.max(a,b));
   }
   if(enter<=leave&&enter<nearest){nearest=enter;best=slot;}
  }
  return best;
 }
}
