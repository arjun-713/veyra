// The map as the viewer draws it. Each frame carries the cells its scan
// touched; this keeps the recent ones so the picture is a continuous map and
// not one scan's rings. Display only: nothing here feeds back into the mapper.
import type {Json} from '../core.ts';
import {ShadeGrid} from './shade.ts';

export const ROW=17, LAYERS=15, POINT=17;
export const BASE_CELL_M=.05;
/** Room for the last 40 scans at the finest map detail (measured: 390,000). */
export const CAPACITY=450_000, MAX_POINTS=100_000;
const LEVELS=4, OFFSET=2**20, SPAN=2**21, CLASSES=20;
/** One in this many untouched cells is relit per scan; the rest wait a turn. */
const RELIGHT=32;

/** Same limit as the mapper's vehicle profile: higher than this is no step. */
export const STEP_M=.12;
export const MOVING_THRESHOLD=.5;

/** Cars, cyclists and people move, so only the newest scan places them. */
export const isMover=(id:number)=>id>=1&&id<=8;

/** 0 drivable, 1 blocked, 2 unknown. The cell's evidence is an average over its
 * returns, so many ground hits can outvote the car standing on them. Whatever
 * stands higher than a step blocks the cell regardless. */
export function drivability(evidence:number,standing:number):0|1|2{
 if(standing>STEP_M||evidence<0)return 1;
 return evidence>0?0:2;
}
/** 0 moving, 1 could move but is still, 2 cannot move. */
export const movement=(id:number,motion:number):0|1|2=>isMover(id)?motion>=MOVING_THRESHOLD?0:1:2;
/** 0 to 3 for 5, 10, 20 and 40 cm. */
export const levelOf=(size:number)=>size<.075?0:size<.15?1:size<.3?2:3;

/** What the views need of a cell, in one byte: two bits each. */
export const unpack=(state:number)=>({drivable:state&3,moving:state>>2&3,level:state>>4&3});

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

/** Everything one picture needs, ready for the graphics card. Reused: a set
 * travels to the worker, comes back filled, and is returned once replaced. */
export interface Picture {
 /** Display x, base height, display z and cell size, per cell. */
 place:Float32Array;
 tall:Float32Array;
 /** Class, packed state, light and label confidence, per cell. */
 kind:Uint8Array;
 /** LiDAR points behind each cell. */
 points:Float32Array;
 /** Raw scan positions in display coordinates. */
 spots:Float32Array;
}
export const createPicture=(capacity=CAPACITY,spots=MAX_POINTS):Picture=>({
 place:new Float32Array(capacity*4),tall:new Float32Array(capacity),kind:new Uint8Array(capacity*4),
 points:new Float32Array(capacity),spots:new Float32Array(spots*3),
});
export const pictureBuffers=(p:Picture)=>[p.place,p.tall,p.kind,p.points,p.spots].map(part=>part.buffer as ArrayBuffer);

/** How many cells fall in each class (0–19), drivability (20–22), movement
 * (23–25) and size (26–29). */
export const TALLY=30, DRIVABLE_AT=20, MOVING_AT=23, LEVEL_AT=26;

export class CellField {
 readonly capacity:number;
 /** Scans a cell stays on screen after it was last seen. */
 window:number;
 count=0;
 readonly place:Float32Array;
 readonly tall:Float32Array;
 readonly kind:Uint8Array;
 readonly points:Float32Array;
 readonly tally=new Uint32Array(TALLY);
 private readonly keys:Float64Array;
 private readonly homes:Int32Array;
 private readonly seen:Int32Array;
 /** Open addressing, slot+1 per entry. A Map took most of each scan's time. */
 private readonly table:Int32Array;
 private readonly mask:number;
 /** Cell sizes ever stored near each 40 cm tile, one bit each: tells which
  * overlaps are worth looking up. Shared entries only cost a lookup. */
 private readonly sizes=new Uint8Array(2**20);
 private readonly shade=new ShadeGrid();
 private generation=-1;
 private index=-1;
 private source='';

 constructor(capacity=CAPACITY,window=40){
  this.capacity=capacity;this.window=window;
  const cells=createPicture(capacity,0);
  this.place=cells.place;this.tall=cells.tall;this.kind=cells.kind;this.points=cells.points;
  this.keys=new Float64Array(capacity);this.homes=new Int32Array(capacity);this.seen=new Int32Array(capacity);
  let size=16;while(size<capacity*2)size*=2;
  this.table=new Int32Array(size);this.mask=size-1;
 }

 clear():void{this.table.fill(0);this.sizes.fill(0);this.tally.fill(0);this.count=0;this.generation=-1;this.index=-1;this.source='';}

 /** Returns false when the frame was already applied. */
 push(meta:Json,rows:Float32Array,layers:Float32Array|null):boolean{
  const source=`${meta.dataset}|${meta.sequence}`;
  if(meta.generation===this.generation&&meta.index===this.index&&source===this.source)return false;
  // Another recording, a loop or a backwards seek starts a new picture. So
  // does sensor-frame data, whose cells do not share a world position.
  if(source!==this.source||meta.index<this.index||meta.pose_available===false)this.clear();
  this.source=source;this.generation=meta.generation;this.index=meta.index;
  const total=Math.floor(rows.length/ROW),oldest=this.oldestKept(total);
  for(let slot=this.count-1;slot>=0;slot--)
   if(isMover(this.kind[slot*4])||this.seen[slot]<oldest)this.remove(slot);
  for(let i=0;i<total;i++)this.add(rows,layers,i);
  return true;
 }

 /** The window, shortened if the arriving cells would not fit otherwise: the
  * road ahead matters more than the road far behind. */
 private oldestKept(arriving:number):number{
  let oldest=this.index-this.window;
  if(this.count+arriving<=this.capacity)return oldest;
  const ages=new Map<number,number>();
  for(let slot=0;slot<this.count;slot++)ages.set(this.seen[slot],(ages.get(this.seen[slot])??0)+1);
  let kept=this.count;
  for(const scan of [...ages.keys()].sort((a,b)=>a-b)){
   if(scan>=oldest&&kept+arriving<=this.capacity)break;
   kept-=ages.get(scan)!;oldest=Math.max(oldest,scan+1);
  }
  return oldest;
 }

 private add(rows:Float32Array,layers:Float32Array|null,i:number):void{
  const o=i*ROW,size=rows[o+3];
  if(!(size>0))return;
  const level=levelOf(size),ix=Math.floor(rows[o]/size),iy=Math.floor(rows[o+1]/size);
  if(Math.abs(ix)>=OFFSET||Math.abs(iy)>=OFFSET)return;
  let slot=this.find(level,ix,iy);
  if(slot>=0)this.tell(slot,-1);
  else{
   this.dropOverlaps(level,ix,iy);
   if(this.count===this.capacity)return;
   slot=this.insert(level,ix,iy);
  }
  let base=rows[o+2],height=0;
  if(layers){const c=column(base,layers,i*LAYERS);base=c.base;height=c.height;}
  const id=rows[o+4]>=0&&rows[o+4]<CLASSES?rows[o+4]|0:0,at=slot*4;
  this.place[at]=rows[o];this.place[at+1]=base;this.place[at+2]=-rows[o+1];this.place[at+3]=size;
  this.tall[slot]=height;this.points[slot]=rows[o+13];
  this.kind[at]=id;
  this.kind[at+1]=drivability(rows[o+7],height)|movement(id,rows[o+5])<<2|level<<4;
  this.kind[at+3]=Math.max(0,Math.min(1,rows[o+9]||0))*255;
  this.seen[slot]=this.index;
  this.tell(slot,1);
 }
 private tell(slot:number,by:number):void{
  const {tally,kind}=this,state=kind[slot*4+1];
  tally[kind[slot*4]]+=by;tally[DRIVABLE_AT+(state&3)]+=by;tally[MOVING_AT+(state>>2&3)]+=by;tally[LEVEL_AT+(state>>4&3)]+=by;
 }

 /** Light the cells. `complete` relights all of them; otherwise the
  * ones this scan did not touch take turns, which no eye notices in motion. */
 finish(x:number,y:number,complete:boolean):void{
  const {place,tall,kind,seen,shade,count,index}=this;
  shade.begin(x,y);
  for(let slot=0,at=0;slot<count;slot++,at+=4)
   if(tall[slot]>.2)shade.raise(place[at],-place[at+2],place[at+1]+tall[slot]);
  const turn=index&RELIGHT-1;
  for(let slot=0,at=0;slot<count;slot++,at+=4)
   if(complete||seen[slot]===index||(slot&RELIGHT-1)===turn)
    kind[at+2]=shade.light(place[at],-place[at+2],place[at+1]+tall[slot])*255;
 }

 copyTo(picture:Picture):void{
  const n=this.count;
  picture.place.set(this.place.subarray(0,n*4));picture.tall.set(this.tall.subarray(0,n));
  picture.kind.set(this.kind.subarray(0,n*4));picture.points.set(this.points.subarray(0,n));
 }

 private home(level:number,ix:number,iy:number):number{
  let h=Math.imul(ix,0x9e3779b1)^Math.imul(iy,0x85ebca6b)^Math.imul(level+1,0x27d4eb2f);
  h^=h>>>15;h=Math.imul(h,0x2c1b3c6d);h^=h>>>13;
  return h&this.mask;
 }
 private find(level:number,ix:number,iy:number):number{
  const key=((ix+OFFSET)*SPAN+(iy+OFFSET))*LEVELS+level;
  for(let at=this.home(level,ix,iy);;at=at+1&this.mask){
   const slot=this.table[at]-1;
   if(slot<0||this.keys[slot]===key)return slot;
  }
 }
 private insert(level:number,ix:number,iy:number):number{
  const slot=this.count++;let at=this.homes[slot]=this.home(level,ix,iy);
  while(this.table[at])at=at+1&this.mask;
  this.table[at]=slot+1;this.keys[slot]=((ix+OFFSET)*SPAN+(iy+OFFSET))*LEVELS+level;
  return slot;
 }
 private entry(slot:number):number{
  let at=this.homes[slot];
  while(this.table[at]!==slot+1)at=at+1&this.mask;
  return at;
 }

 /** The mapper never holds a cell and its parent; neither may the picture
  * after the mapper split or merged between two scans. */
 private dropOverlaps(level:number,ix:number,iy:number):void{
  const shift=LEVELS-1-level,tile=(Math.imul(ix>>shift,0x9e3779b1)^Math.imul(iy>>shift,0x85ebca6b))>>>12,sizes=this.sizes[tile];
  this.sizes[tile]=sizes|1<<level;
  for(let up=level+1;up<LEVELS;up++){
   if(!(sizes&1<<up))continue;
   const scale=2**(up-level),slot=this.find(up,Math.floor(ix/scale),Math.floor(iy/scale));
   if(slot>=0)this.remove(slot);
  }
  for(let down=level-1;down>=0;down--){
   if(!(sizes&1<<down))continue;
   const scale=2**(level-down);
   for(let dx=0;dx<scale;dx++)for(let dy=0;dy<scale;dy++){
    const slot=this.find(down,ix*scale+dx,iy*scale+dy);
    if(slot>=0)this.remove(slot);
   }
  }
 }
 private remove(slot:number):void{
  this.tell(slot,-1);
  // Close the gap in the probe sequence, so no lookup ends early.
  let gap=this.entry(slot);
  for(let at=gap+1&this.mask;this.table[at];at=at+1&this.mask){
   const home=this.homes[this.table[at]-1];
   if((at-home&this.mask)>=(at-gap&this.mask)){this.table[gap]=this.table[at];gap=at;}
  }
  this.table[gap]=0;
  const last=--this.count;
  if(slot===last)return;
  this.table[this.entry(last)]=slot+1;
  this.place.copyWithin(slot*4,last*4,last*4+4);this.kind.copyWithin(slot*4,last*4,last*4+4);
  this.tall[slot]=this.tall[last];this.points[slot]=this.points[last];
  this.keys[slot]=this.keys[last];this.homes[slot]=this.homes[last];this.seen[slot]=this.seen[last];
 }
}

/** Nearest cell hit by a ray in display coordinates, or -1. */
export function pick({place,tall}:Pick<Picture,'place'|'tall'>,count:number,origin:ArrayLike<number>,direction:ArrayLike<number>):number{
 let best=-1,nearest=Infinity;
 for(let slot=0,at=0;slot<count;slot++,at+=4){
  const half=place[at+3]/2,base=place[at+1];
  let enter=0,leave=nearest;
  for(let axis=0;axis<3&&enter<=leave;axis++){
   const low=axis===1?base-.03:place[at+axis]-half,high=axis===1?base+Math.max(tall[slot],.03):place[at+axis]+half;
   const inverse=1/direction[axis],a=(low-origin[axis])*inverse,b=(high-origin[axis])*inverse;
   enter=Math.max(enter,Math.min(a,b));leave=Math.min(leave,Math.max(a,b));
  }
  if(enter<=leave&&enter<nearest){nearest=enter;best=slot;}
 }
 return best;
}
