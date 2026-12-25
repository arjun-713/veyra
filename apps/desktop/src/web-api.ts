// The same interface served by `python -m runtime.web`.
import {reportConnectionError,type VeyraAPI} from './api.ts';
import type {Json} from './core.ts';
import {createVisualizationSubscription,readSavedFrame} from './visualization-transport.ts';

async function json(response:Response):Promise<Json>{
 const value=await response.json() as Json;
 if(!response.ok)throw new Error(value.error??`The Veyra server answered ${response.status}.`);
 return value;
}

export function createWebAPI():VeyraAPI{
 const events=new EventSource('/api/events');
 const listeners=new Set<(event:Json)=>void>();
 let latest:Json|null=null;
 events.onmessage=message=>{
  const event=JSON.parse(message.data) as Json;
  if(event.type==='status')latest=event;
  for(const listener of listeners)listener(event);
 };
 // EventSource reconnects by itself; this only says why nothing moves.
 events.onerror=()=>reportConnectionError('The Veyra server is not answering. Check that it is still running in its terminal.');
 const subscribe=(callback:(event:Json)=>void)=>{
  listeners.add(callback);if(latest)callback(latest);
  return()=>{listeners.delete(callback);};
 };
 const command=async(name:string,args:Json={})=>{
  const response=await json(await fetch('/api/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({command:name,args})}));
  if(response.ok===false)throw new Error(response.error?.message??`${name} failed.`);
  return response;
 };
 return {
  command,
  configure:config=>command('configure',{config}),
  inspect:(dataset,root)=>command('datasets',{dataset,root}),
  folders:async path=>await json(await fetch(`/api/folders${path?`?path=${encodeURIComponent(path)}`:''}`)) as Awaited<ReturnType<NonNullable<VeyraAPI['folders']>>>,
  report:async()=>json(await fetch('/api/report')),
  diagnostics:()=>command('diagnostics'),
  save:async(name,content)=>{
   const link=document.createElement('a');link.href=URL.createObjectURL(content);link.download=name;link.click();
   setTimeout(()=>URL.revokeObjectURL(link.href),1000);
   return true;
  },
  onEvent:subscribe,
  readFrame:position=>readSavedFrame(async()=>{
   const response=await fetch(`/api/replay?position=${position}`);
   if(!response.ok)await json(response);
   return response.arrayBuffer();
  }),
  onFrame:createVisualizationSubscription({
   listen:async notify=>{
    const forward=(event:Json)=>{if(event.type==='frame')notify();};
    listeners.add(forward);return()=>{listeners.delete(forward);};
   },
   enable:async()=>undefined,
   pull:async()=>(await fetch('/api/frame')).arrayBuffer(),
   schedule:callback=>requestAnimationFrame(callback),cancel:id=>cancelAnimationFrame(id),
   onError:reportConnectionError,
  }),
 };
}
