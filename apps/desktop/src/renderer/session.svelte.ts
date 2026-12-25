import {CONNECTION_ERROR,type VeyraAPI} from '../api';
import type {Json,WireFrame} from '../core';
import {acceptBenchmarkReport} from './benchmark-report';
import {acceptFrame} from './session';
import {configuration,defaultChoice,remember,scenes,sceneOf,SENSOR_HZ,type Choice,type Recent} from './recording';

/** Scans replayed before the one the user jumps to. */
const LEAD_SCANS=24;
export type Stage='setup'|'opening'|'building'|'ready';
const RECENTS='veyra.recent-recordings',OPEN='veyra.open-map';
const text=(error:unknown)=>error instanceof Error?error.message:String(error);

/** One recording from folder to finished map. The runtime prepares every
 * frame once and shows it as it goes; when done, the map plays by itself. */
export class Session {
 status=$state<Json>({state:'unconfigured',index:0,frames:0});
 catalog=$state.raw<Json|null>(null);
 choice=$state<Choice>({scene:'',neural:false,policy:'distance_lod'});
 /** What the current map was built from; the form may since have changed. */
 built=$state.raw<{catalog:Json;choice:Choice}|null>(null);
 frame=$state.raw<WireFrame|null>(null);
 stage=$state<Stage>('setup');
 busy=$state(false);
 error=$state('');
 recents=$state.raw<Recent[]>([]);
 measurement=$state.raw<{state:'idle'|'running'|'done';progress:Json|null;report:Json|null}>({state:'idle',progress:null,report:null});
 buildStart=$state.raw<{done:number;at:number}|null>(null);
 private playing=$state<boolean|null>(null);
 private seekTarget=$state<number|null>(null);
 private arrived:((index:number)=>void)|null=null;
 private readonly api:VeyraAPI;

 constructor(api:VeyraAPI){
  this.api=api;
  try{const saved=JSON.parse(localStorage.getItem(RECENTS)??'[]');if(Array.isArray(saved))this.recents=saved;}catch{/* first run, or storage is off */}
 }

 get running(){return this.playing??this.status.state==='running';}
 get canBrowse(){return !this.api.chooseFolder;}
 folders=(path?:string)=>this.api.folders!(path);

 /** `resumed` runs when a reloaded page finds its map still open. */
 connect(resumed:()=>void):()=>void{
  const offEvent=this.api.onEvent(event=>{if(event.type==='status'&&this.resume(event))resumed();this.receive(event);});
  const offFrame=this.api.onFrame(frame=>{
   // Frames of a recording that was just replaced can still be in flight.
   if(this.stage==='setup'||frame.metadata.generation<(this.status.generation??0))return;
   try{if(acceptFrame(frame,this.frame)){this.frame=frame;this.arrived?.(frame.metadata.index);}}
   catch(error){this.error=text(error);}
  });
  const lost=(event:Event)=>{this.error=(event as CustomEvent<string>).detail;};
  window.addEventListener(CONNECTION_ERROR,lost);
  return()=>{offEvent();offFrame();window.removeEventListener(CONNECTION_ERROR,lost);};
 }

 private async attempt<T>(work:()=>Promise<T>):Promise<T|undefined>{
  if(this.busy)return undefined;
  this.busy=true;this.error='';
  try{return await work();}catch(error){this.error=text(error);return undefined;}
  finally{this.busy=false;}
 }

 async chooseFolder(){const root=await this.api.chooseFolder!();if(root)await this.inspect(root);}
 inspect(root:string,dataset='auto'){
  return this.attempt(async()=>{
   const response=await this.api.inspect(dataset,root);
   const catalog=(response.result??response) as Json;
   // Two formats that look alike are for the user to tell apart; anything else is an error.
   if(catalog.dataset?!scenes(catalog).length:!catalog.candidates?.length)throw new Error(catalog.diagnostics?.[0]??'No supported frames found');
   this.catalog=catalog;
   if(catalog.dataset){
    this.choice=defaultChoice(catalog);
    this.recents=remember(this.recents,{root:catalog.root,dataset:catalog.dataset,name:catalog.name});
    try{localStorage.setItem(RECENTS,JSON.stringify(this.recents));}catch{/* recents are a convenience */}
   }
   return catalog;
  });
 }

 /** Returns true once the first frame is on screen and the build is running. */
 async build():Promise<boolean>{
  const catalog=this.catalog!,choice={...this.choice};
  this.stage='opening';this.frame=null;this.buildStart=null;
  this.measurement={state:'idle',progress:null,report:null};
  const opened=await this.attempt(async()=>{
   this.follow(await this.api.configure(configuration(catalog,choice)));
   this.built={catalog,choice};
   try{sessionStorage.setItem(OPEN,JSON.stringify(this.built));}catch{/* a reload then starts over */}
   // The first frame starts the background build of the whole recording.
   this.follow(await this.api.command('step'));
   return true;
  });
  if(!opened){this.stage='setup';return false;}
  if(this.stage==='opening')this.stage='building';
  this.advance();
  return true;
 }

 private resume(status:Json):boolean{
  if(this.built||this.busy||!['preparing','ready'].includes(status.auto_replay?.state))return false;
  try{
   const open=JSON.parse(sessionStorage.getItem(OPEN)??'null');
   if(open?.choice?.scene!==status.sequence||open.choice.policy!==status.policy)return false;
   this.catalog=open.catalog;this.choice={...open.choice};this.built=open;this.stage='building';
   return true;
  }catch{return false;}
 }

 private follow(response:Json){if(response?.status)this.update(response.status);}
 private update(next:Json){
  // Events and responses race; an older session must not overwrite this one.
  if(typeof next.generation==='number'&&next.generation<(this.status.generation??0))return;
  this.status={...this.status,...next};
 }

 private receive(event:Json){
  if(event.type==='status'){this.update(event);this.advance();}
  else if(event.type==='diagnostics')this.error=event.diagnostic?.message??'The runtime rejected an update.';
  else if(event.type==='benchmark')void this.measured(event);
 }

 private advance(){
  if(this.stage!=='building')return;
  const build=this.status.auto_replay??{};
  if(build.state==='failed'){this.error=build.error??'The map could not be built.';this.stage='setup';}
  else if(build.state==='preparing'){this.buildStart??={done:build.done,at:Date.now()};}
  else if(build.state==='ready'&&build.path){this.stage='ready';void this.present(build.path);}
 }
 private async present(path:string){
  try{
   this.follow(await this.api.command('replay_open',{path,fps:SENSOR_HZ}));
   this.follow(await this.api.command('start'));
  }catch(error){this.error=text(error);this.stage='setup';}
 }

 async play(running=!this.running){
  this.playing=running;
  try{this.follow(await this.api.command(running?'start':'pause'));}
  catch(error){this.error=text(error);}
  finally{this.playing=null;}
 }
 /** Frame the timeline shows: where the user is heading, else where it is. */
 get position():number{return this.seekTarget??Math.max(0,this.status.index??0);}
 /** Dragging the timeline asks for many frames; only the newest is fetched.
  * Once it rests, the scans leading up to it are replayed first, so the map
  * there is as complete as it was when the vehicle arrived. */
 async seek(index:number){
  const idle=this.seekTarget===null;this.seekTarget=index;
  if(!idle)return;
  // A frame counts once it is on screen: the runtime only keeps the newest.
  const show=async(target:number)=>{
   const seen=new Promise<void>(done=>{this.arrived=index=>{if(index===target)done();};setTimeout(done,400);});
   this.follow(await this.api.command('seek',{index:target}));await seen;
  };
  try{
   for(;;){
    const target:number=this.seekTarget!,step=target===(this.status.index??0)+1;
    await show(target);
    if(!step)await new Promise(done=>setTimeout(done,120));
    if(this.seekTarget!==target)continue;
    for(let at=Math.max(0,target-LEAD_SCANS);!step&&at<=target&&this.seekTarget===target;at++)await show(at);
    if(this.seekTarget===target)break;
   }
  }catch(error){this.error=text(error);}
  finally{this.seekTarget=null;this.arrived=null;}
 }
 async speed(value:number){try{this.follow(await this.api.command('speed',{speed:value}));}catch(error){this.error=text(error);}}

 get plan(){
  const total=sceneOf(this.built!.catalog,this.built!.choice.scene)!.frames as number;
  const count=Math.min(60,total);
  return {count,warmup_frames:Math.min(10,Math.floor(count/3)),repetitions:1};
 }
 async measure(){
  const plan=this.plan;
  this.error='';this.measurement={state:'running',progress:null,report:this.measurement.report};
  try{this.follow(await this.api.command('benchmark',plan));}
  catch(error){this.measurement={...this.measurement,state:this.measurement.report?'done':'idle'};this.error=text(error);}
 }
 async cancelMeasure(){try{await this.api.command('benchmark_cancel');}catch(error){this.error=text(error);}}
 private async measured(event:Json){
  const previous=this.measurement.report,stop=()=>{this.measurement={state:previous?'done':'idle',progress:null,report:previous};};
  if(event.state==='running')this.measurement={...this.measurement,state:'running',progress:event.progress??null};
  else if(event.state==='complete'){
   try{this.measurement={state:'done',progress:null,report:acceptBenchmarkReport(await this.api.report(event.artifact),'generated').report};}
   catch(error){stop();this.error=text(error);}
  }else{stop();if(event.state==='error')this.error=text(event.error?.message??event.error);}
 }

 async saveReport(){await this.save('veyra-results.json',async()=>this.measurement.report);}
 async saveProblem(){await this.save('veyra-problem-report.json',()=>this.api.diagnostics());}
 private async save(name:string,read:()=>Promise<unknown>){
  try{await this.api.save(name,new Blob([JSON.stringify(await read(),null,2)+'\n'],{type:'application/json'}));}
  catch(error){this.error=text(error);}
 }
 async saveImage(){
  const canvas=document.querySelector<HTMLCanvasElement>('.canvas canvas');
  try{
   const image=await new Promise<Blob|null>(done=>canvas?canvas.toBlob(done,'image/png'):done(null));
   if(!image)throw new Error('There is no map to save yet.');
   await this.api.save(`veyra-${this.status.sequence??'map'}.png`,image);
  }catch(error){this.error=text(error);}
 }
}
