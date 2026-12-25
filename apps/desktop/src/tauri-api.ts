import {invoke} from '@tauri-apps/api/core';
import {listen} from '@tauri-apps/api/event';
import {open,save} from '@tauri-apps/plugin-dialog';
import {writeFile} from '@tauri-apps/plugin-fs';
import {reportConnectionError,type VeyraAPI} from './api';
import type {Json} from './core';
import {createVisualizationSubscription,readSavedFrame} from './visualization-transport';

export const runningInDesktop=()=>typeof window!=='undefined'&&'__TAURI_INTERNALS__' in window;

export function createTauriAPI():VeyraAPI{
 return {
  command:(command,args={})=>invoke<Json>('runtime_command',{command,args}),
  configure:config=>invoke<Json>('runtime_configure',{config}),
  inspect:(dataset,root)=>invoke<Json>('choose_dataset',{dataset,root}),
  chooseFolder:async()=>{
   const selected=await open({directory:true,multiple:false,title:'Open a LiDAR recording'});
   return typeof selected==='string'?selected:null;
  },
  report:path=>invoke<Json>('read_benchmark_artifact',{path}),
  diagnostics:()=>invoke<Json>('export_diagnostics'),
  save:async(name,content)=>{
   const extension=name.split('.').at(-1)!;
   const target=await save({title:'Save',defaultPath:name,filters:[{name:extension.toUpperCase(),extensions:[extension]}]});
   if(typeof target!=='string')return false;
   await writeFile(target,new Uint8Array(await content.arrayBuffer()));
   return true;
  },
  onEvent:callback=>{
   let stop:(()=>void)|null=null,disposed=false;
   void listen<Json>('veyra://event',event=>callback(event.payload))
    .then(detach=>{if(disposed)detach();else stop=detach;}).catch(reportConnectionError);
   return()=>{disposed=true;stop?.();};
  },
  readFrame:position=>readSavedFrame(()=>invoke<ArrayBuffer>('read_replay_frame',{position})),
  onFrame:createVisualizationSubscription({
   listen:notify=>listen('veyra://visualization-ready',notify),
   enable:()=>invoke('runtime_visualization_transport',{raw:true}),
   pull:()=>invoke<ArrayBuffer>('take_visualization'),
   schedule:callback=>requestAnimationFrame(callback),cancel:id=>cancelAnimationFrame(id),
   onError:reportConnectionError,
  }),
 };
}
