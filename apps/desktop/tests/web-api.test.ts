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
});
