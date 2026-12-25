// Turns scans into pictures, off the drawing thread so motion never stutters.
import type {Json,WireFrame} from '../core.ts';
import {CellField,LAYERS,MAX_POINTS,POINT,ROW,pictureBuffers,type Picture} from './cell-field.ts';

export interface Job {
 id:number;scan:WireFrame;
 /** Forget earlier scans first. */
 restart:boolean;
 /** Where to put the picture. Without it the scan is only remembered. */
 into:Picture|null;
 /** Relight everything: for a picture that will be looked at, not passed by. */
 complete:boolean;
 /** Scans a cell stays on screen. */
 window:number;
}
export interface Scene {id:number;meta:Json;picture:Picture;count:number;spots:number;tally:Uint32Array}

function floats(bytes:Uint8Array,offset:number,count:number):Float32Array{
 const start=bytes.byteOffset+offset;
 return start%4?new Float32Array(bytes.slice(offset,offset+count*4).buffer):new Float32Array(bytes.buffer,start,count);
}

export class SceneBuilder {
 readonly field:CellField;
 constructor(field=new CellField()){this.field=field;}
 run({id,scan,restart,into,complete,window}:Job):Scene|null{
  const {metadata:meta,payload}=scan,{field}=this,section=meta.physical_layers;
  if(restart)field.clear();
  field.window=window;
  field.push(meta,floats(payload,meta.cells.offset,meta.cells.count*ROW),section?floats(payload,section.offset,section.count*LAYERS):null);
  if(!into)return null;
  field.finish(meta.pose?.[3]??0,meta.pose?.[7]??0,complete);field.copyTo(into);
  const spots=Math.min(meta.points.count,MAX_POINTS,into.spots.length/3),rows=floats(payload,meta.points.offset,spots*POINT);
  for(let i=0;i<spots;i++){const o=i*POINT;into.spots[i*3]=rows[o];into.spots[i*3+1]=rows[o+2];into.spots[i*3+2]=-rows[o+1];}
  return {id,meta,picture:into,count:field.count,spots,tally:field.tally.slice()};
 }
}

export type Build=(job:Job)=>void;
/** Runs jobs in order in a worker. */
export function createSceneWorker(done:(scene:Scene)=>void,failed:(message:string)=>void):{build:Build;close:()=>void}{
 const worker=new Worker(new URL('./scene.worker.ts',import.meta.url),{type:'module'});
 worker.onmessage=event=>done(event.data as Scene);
 worker.onerror=event=>failed(`The map could not be drawn: ${event.message||'the drawing worker did not start'}`);
 return {
  build:job=>worker.postMessage(job,[job.scan.payload.buffer as ArrayBuffer,...job.into?pictureBuffers(job.into):[]]),
  close:()=>worker.terminate(),
 };
}
