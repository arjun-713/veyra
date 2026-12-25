// Plays a finished map. The page keeps the time and reads scans by number, a
// few ahead, so every scan reaches the picture: none is lost when the window
// is covered or the computer is briefly busy. Playback waits instead.
import type {WireFrame} from '../core.ts';
import {createPicture,type Picture} from './cell-field.ts';
import type {Build,Scene} from './scene.ts';

export const RATES=[15,30,60] as const;
/** Pictures kept ready beyond the one on screen. */
const AHEAD=3,READS=4;
/** Scans behind the one asked for: enough to recognise the place at once. */
const GLANCE=5;

interface Recording {frames:number;read:(index:number)=>Promise<WireFrame>}
interface Step {index:number;draw:boolean;restart:boolean;urgent:boolean}

export class Player {
 fps:number=30;
 playing=false;
 /** Scans a cell stays on screen; a jump replays as many, so the map there
  * is the one playback would have shown. */
 window=40;
 current:Scene|null=null;
 onShow:(scene:Scene)=>void=()=>{};
 onError:(error:unknown)=>void=()=>{};
 private readonly build:Build;
 private readonly spare:Picture[];
 private readonly ready:Scene[]=[];
 private readonly expected=new Map<number,{index:number;epoch:number;urgent:boolean}>();
 private readonly reads=new Map<number,Promise<WireFrame>>();
 private recording:Recording|null=null;
 private plan:Step[]=[];
 private next=0;
 private epoch=0;
 private nextId=0;
 private due=0;
 private wake:(()=>void)|null=null;
 private target:number|null=null;
 private glancing=false;
 private fresh=true;

 constructor(build:Build,picture:()=>Picture=createPicture){
  this.build=build;this.spare=Array.from({length:AHEAD+2},()=>picture());
 }

 get frames(){return this.recording?.frames??0;}
 /** The scan being looked at: where a jump is heading, else what is shown. */
 get position(){return this.target??this.current?.meta.index??0;}

 open(recording:Recording):void{
  this.reset();this.recording=recording;this.playing=true;
  this.plan=[];this.next=0;this.restartAt(0);
  void this.run(this.epoch);
 }
 close():void{this.reset();if(this.current)this.spare.push(this.current.picture);this.current=null;this.fresh=true;}
 private reset():void{
  this.epoch++;this.recording=null;this.playing=false;this.target=null;this.glancing=false;this.reads.clear();
  this.drop();this.signal();
 }
 private drop():void{for(const scene of this.ready.splice(0)){this.expected.delete(scene.id);this.spare.push(scene.picture);}}
 /** Cleared before it is called: a new reader may already be waiting. */
 private signal():void{const wake=this.wake;this.wake=null;wake?.();}

 /** A scan of a map still being built, shown as soon as it is drawn. */
 live(scan:WireFrame):void{
  if(this.recording)return;
  // Without a free picture the scan is still remembered.
  this.post(scan,{index:scan.metadata.index,draw:this.spare.length>0,restart:this.fresh,urgent:true},false);
  this.fresh=false;
 }

 seek(index:number):void{
  if(!this.recording)return;
  index=Math.max(0,Math.min(this.frames-1,index));
  // The next scans are usually drawn already.
  if(this.target===null&&this.ready.some(scene=>scene.meta.index===index)){
   while(this.ready[0].meta.index!==index)this.spare.push(this.ready.shift()!.picture);
   this.expectUrgent(this.ready[0]);
   return;
  }
  this.target=index;
  // While dragging, a glance already under way finishes; the newest target is next.
  if(!this.glancing)this.jump(index);
 }
 private expectUrgent(scene:Scene):void{this.expected.set(scene.id,{index:scene.meta.index,epoch:this.epoch,urgent:true});}

 private restartAt(index:number):void{
  const lead=(from:number,urgent:boolean):Step[]=>{
   const first=Math.max(0,from);
   return Array.from({length:index-first+1},(_,i)=>({index:first+i,draw:first+i===index,restart:i===0,urgent}));
  };
  const all=lead(index-this.window,true);
  this.plan=all.length>GLANCE+1?[...lead(index-GLANCE,true),...all]:all;
  this.next=index+1;
 }
 private jump(index:number):void{
  this.epoch++;this.drop();this.glancing=true;this.restartAt(index);this.signal();
  void this.run(this.epoch);
 }

 private async run(epoch:number):Promise<void>{
  const upcoming=(count:number)=>{
   const list=this.plan.slice(0,count).map(step=>step.index);
   for(let index=this.next;list.length<count;index++)list.push(index%this.frames);
   return list;
  };
  try{
   while(epoch===this.epoch&&this.recording){
    const step=this.plan[0]??{index:this.next%this.frames,draw:true,restart:false,urgent:false};
    if(step.draw&&!this.spare.length){await new Promise<void>(done=>{this.wake=done;});continue;}
    const wanted=upcoming(Math.min(READS,this.frames));
    for(const index of this.reads.keys())if(!wanted.includes(index))this.reads.delete(index);
    for(const index of wanted)if(!this.reads.has(index)){
     const read=this.recording.read(index);read.catch(()=>{});this.reads.set(index,read);
    }
    const scan=await this.reads.get(step.index)!;
    // A drawn picture may have been claimed while this scan was read.
    if(epoch!==this.epoch)return;
    this.reads.delete(step.index);
    if(this.plan.length)this.plan.shift();else this.next=step.index+1;
    this.post(scan,step,step.urgent||!this.playing);
   }
  }catch(error){if(epoch===this.epoch){this.playing=false;this.target=null;this.glancing=false;this.onError(error);}}
 }
 private post(scan:WireFrame,{index,draw,restart,urgent}:Step,complete:boolean):void{
  const id=++this.nextId,into=draw?this.spare.pop()??null:null;
  if(into)this.expected.set(id,{index,epoch:this.epoch,urgent});
  this.build({id,scan,restart,into,complete,window:this.window});
 }

 /** A picture came back from the worker. */
 built=(scene:Scene):void=>{
  if(this.expected.get(scene.id)?.epoch!==this.epoch){
   this.expected.delete(scene.id);this.spare.push(scene.picture);this.signal();return;
  }
  this.ready.push(scene);
 };

 /** Called once per screen refresh. Returns a picture when it is time for one. */
 tick(now:number):Scene|null{
  const scene=this.ready[0];
  if(!scene)return null;
  const urgent=this.expected.get(scene.id)?.urgent;
  if(!urgent){
   if(!this.playing||now<this.due-2)return null;
   const period=1000/this.fps;
   // After a wait, carry on from here; never rush to catch up.
   this.due=now-this.due>period?now+period:this.due+period;
  }else this.due=now+1000/this.fps;
  this.ready.shift();this.expected.delete(scene.id);
  if(this.current)this.spare.push(this.current.picture);
  this.current=scene;this.signal();
  if(urgent&&this.target!==null){
   const target=this.target;
   if(target!==scene.meta.index)this.jump(target);
   else{this.glancing=false;if(!this.plan.length)this.target=null;}
  }
  this.onShow(scene);
  return scene;
 }
}
