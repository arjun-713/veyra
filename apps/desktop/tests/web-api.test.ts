import assert from 'node:assert/strict';
import {beforeEach,describe,test} from 'node:test';
import {createWebAPI} from '../src/web-api.ts';

class Events{static last:Events;onmessage:any;onerror:any;constructor(){Events.last=this;}send(event:unknown){this.onmessage({data:JSON.stringify(event)});}}
const calls:any[]=[];let reply:any;
beforeEach(()=>{
 calls.length=0;reply={ok:true,result:{}};
 Object.assign(globalThis,{EventSource:Events,fetch:async(url:string,init:any)=>{calls.push([url,init]);return {ok:!reply.error||reply.type==='response',status:400,json:async()=>reply};}});
});

describe('localhost transport', () => {
 test('sends commands as JSON and returns the response',async()=>{
  reply={type:'response',ok:true,result:{sequences:[]}};
  const result=await createWebAPI().inspect('auto','/data');
  assert.deepEqual(result.result,{sequences:[]});
  assert.equal(calls[0][0],'/api/command');
  assert.deepEqual(JSON.parse(calls[0][1].body),{command:'datasets',args:{dataset:'auto',root:'/data'}});
 });
 test('a failed command rejects with the runtime message',async()=>{
  reply={type:'response',ok:false,error:{code:'X',message:'no such scene'}};
  await assert.rejects(createWebAPI().command('step'),/no such scene/);
  reply={error:'cross-site request refused'};
  await assert.rejects(createWebAPI().command('step'),/cross-site/);
 });
 test('a late subscriber still learns the current status',()=>{
  const api=createWebAPI(),seen:any[]=[];
  Events.last.send({type:'status',state:'ready'});
  const stop=api.onEvent(event=>seen.push(event));
  Events.last.send({type:'status',state:'running'});stop();Events.last.send({type:'status',state:'paused'});
  assert.deepEqual(seen.map(event=>event.state),['ready','running']);
 });
 test('folder paths are escaped',async()=>{
  reply={path:'C:\\a b',folders:[]};
  await createWebAPI().folders!('C:\\a b&c');
  assert.equal(calls[0][0],'/api/folders?path=C%3A%5Ca%20b%26c');
 });
 test('reads a saved scan by position, and says why it cannot',async()=>{
  const meta=new TextEncoder().encode(JSON.stringify({schema_version:3,index:7,points:{offset:0,count:0,stride:68},cells:{offset:0,count:0,stride:68}}));
  const packet=new Uint8Array(16+meta.length),head=new DataView(packet.buffer);
  packet.set([86,89,82,65,1,0,2,0]);head.setUint32(8,meta.length,true);packet.set(meta,16);
  Object.assign(globalThis,{fetch:async(url:string)=>{calls.push([url]);return {ok:true,arrayBuffer:async()=>packet.buffer};}});
  assert.equal((await createWebAPI().readFrame(7)).metadata.index,7);
  assert.equal(calls[0][0],'/api/replay?position=7');
  Object.assign(globalThis,{fetch:async()=>({ok:false,status:400,json:async()=>({error:'no finished map is open'})})});
  await assert.rejects(createWebAPI().readFrame(0),/no finished map/);
 });
});
