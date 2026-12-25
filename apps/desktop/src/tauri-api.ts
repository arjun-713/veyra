import {invoke} from '@tauri-apps/api/core';
import {listen} from '@tauri-apps/api/event';
import {open,save} from '@tauri-apps/plugin-dialog';
import {readTextFile,writeFile,writeTextFile} from '@tauri-apps/plugin-fs';
import type {DesktopAPI} from './api';
import type {Json} from './core';
import {createVisualizationSubscription} from './visualization-transport';

type Unlisten=(()=>void)|undefined;

async function chooseDirectory():Promise<string|null>{
 const selected=await open({directory:true,multiple:false,title:'Choose Veyra dataset directory'});
 return typeof selected==='string'?selected:null;
}

async function openJsonFile(title:string):Promise<Json|null>{
 const selected=await open({directory:false,multiple:false,title,filters:[{name:'JSON',extensions:['json']}]});
 if(typeof selected!=='string')return null;
 const text=await readTextFile(selected);
 if(new TextEncoder().encode(text).byteLength>16*1024*1024)throw new Error('File exceeds 16 MiB');
 const value=JSON.parse(text) as Json;
 if(value.map&&typeof value.map==='object')delete value.map.executable;
 return value;
}

async function saveJsonFile(title:string,value:Json):Promise<boolean>{
 const selected=await save({title,defaultPath:`${title.toLowerCase().replaceAll(' ','-')}.json`,filters:[{name:'JSON',extensions:['json']}]});
 if(typeof selected!=='string')return false;
 const text=JSON.stringify(value,null,2)+'\n';
 if(new TextEncoder().encode(text).byteLength>16*1024*1024)throw new Error('Export exceeds 16 MiB');
 await writeTextFile(selected,text);
 return true;
}

async function saveRendererScreenshot():Promise<boolean>{
 const canvas=document.querySelector<HTMLCanvasElement>('.map-stage canvas')??document.querySelector<HTMLCanvasElement>('canvas');
 if(!canvas)throw new Error('The renderer has no canvas to capture yet. Open Live Mapping first.');
 const selected=await save({title:'Save Veyra renderer screenshot',defaultPath:'veyra-map.png',filters:[{name:'PNG',extensions:['png']}]});
 if(typeof selected!=='string')return false;
 const dataUrl=canvas.toDataURL('image/png');
 const encoded=dataUrl.slice(dataUrl.indexOf(',')+1);
 const binary=atob(encoded);
 const bytes=Uint8Array.from(binary,character=>character.charCodeAt(0));
 await writeFile(selected,bytes);
 return true;
}

export interface TauriDesktopAPI extends DesktopAPI{
 openDataset(dataset:string,root:string,sequence?:string):Promise<Json>;
}

export function createTauriAPI():TauriDesktopAPI{
 const onVisualization=createVisualizationSubscription({
  listen:notify=>listen('veyra://visualization-ready',notify),
  enable:()=>invoke('runtime_visualization_transport',{raw:true}),
  pull:()=>invoke<ArrayBuffer>('take_visualization'),
  schedule:callback=>requestAnimationFrame(callback),cancel:id=>cancelAnimationFrame(id),
  onError:error=>window.dispatchEvent(new CustomEvent('veyra-subscription-error',{detail:String(error)})),
 });
 return {
  info:()=>invoke<Json>('runtime_status').then(status=>({version:'0.1.0',platform:navigator.platform,repo:'tauri',mapper:null,status})),
  command:(command,args={})=>invoke<Json>('runtime_command',{command,args}),
  stop:()=>invoke<Json>('runtime_stop'),
  configure:config=>invoke<Json>('runtime_configure',{config}),
  validateConfig:config=>invoke<Json>('runtime_validate_config',{config}),
  chooseDataset:async dataset=>{const root=await chooseDirectory();return root===null?null:invoke<Json>('choose_dataset',{dataset,root});},
  inspectDataset:(dataset,root)=>invoke<Json>('choose_dataset',{dataset,root}),
  openDataset:(dataset,root,sequence)=>invoke<Json>('open_dataset',{dataset,root,sequence:sequence??null}),
  openConfig:()=>openJsonFile('Open Veyra configuration'),
  saveConfig:config=>saveJsonFile('Veyra configuration',config),
  openReport:()=>openJsonFile('Open Veyra benchmark report'),
  exportReport:report=>saveJsonFile('Veyra benchmark',report),
  loadBenchmarkArtifact:path=>invoke<Json>('read_benchmark_artifact',{path}),
  diagnostics:async()=>{const value=await invoke<Json>('export_diagnostics');return saveJsonFile('Veyra diagnostics',value);},
  screenshot:saveRendererScreenshot,
  restart:()=>invoke<Json>('runtime_command',{command:'restart',args:{}}),
  onEvent:callback=>subscribe<Json>('veyra://event',callback),
  onVisualization,
 };
}

function subscribe<T>(channel:string,callback:(value:T)=>void):()=>void{
 let unlisten:Unlisten;
 let disposed=false;
 void listen<T>(channel,event=>{
  const value=event.payload as T;
  callback(value);
 }).then(value=>{if(disposed)value();else unlisten=value;}).catch(error=>{
  window.dispatchEvent(new CustomEvent('veyra-subscription-error',{detail:String(error)}));
 });
 return()=>{disposed=true;unlisten?.();};
}

export function installTauriAPI():boolean{
 if(typeof window==='undefined'||!('__TAURI_INTERNALS__' in window))return false;
 window.veyra=createTauriAPI();
 return true;
}
