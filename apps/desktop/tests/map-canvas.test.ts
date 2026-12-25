// Real Svelte effects, OrbitControls and WebGL buffers in headless Chrome.
// Set CHROME_BIN to run on another host; no browser package is required.
import assert from 'node:assert/strict';
import {spawn,type ChildProcess} from 'node:child_process';
import {existsSync,mkdtempSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {after,before,test} from 'node:test';
import {createServer,type ViteDevServer} from 'vite';

const chrome=process.env.CHROME_BIN??['/usr/bin/google-chrome','/usr/bin/chromium','/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'].find(existsSync);
const root=fileURLToPath(new URL('..',import.meta.url));
let server:ViteDevServer,browser:ChildProcess,socket:WebSocket,profile:string;
let nextId=0;
const pending=new Map<number,{resolve:(value:any)=>void;reject:(error:Error)=>void}>();
const errors:string[]=[];
async function command(method:string,params:Record<string,unknown>={}){
 const id=++nextId;
 const result=new Promise<any>((resolve,reject)=>pending.set(id,{resolve,reject}));
 socket.send(JSON.stringify({id,method,params}));return result;
}
async function evaluate(expression:string){
 const result=await command('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});
 assert.equal(result.exceptionDetails,undefined,JSON.stringify(result.exceptionDetails));
 return result.result.value;
}
before(async()=>{
 if(!chrome)return;
 server=await createServer({root,configFile:join(root,'vite.renderer.config.ts'),logLevel:'error',server:{port:0,strictPort:false,hmr:false}});
 await server.listen();
 profile=mkdtempSync(join(tmpdir(),'veyra-canvas-test-'));
 browser=spawn(chrome,['--headless','--no-sandbox','--use-angle=swiftshader','--enable-unsafe-swiftshader',
  '--remote-debugging-port=0',`--user-data-dir=${profile}`,'about:blank'],{stdio:['ignore','ignore','pipe']});
 const endpoint=await new Promise<string>((resolve,reject)=>{
  let stderr='';const timeout=setTimeout(()=>reject(new Error('Chrome did not start')),15000);
  browser.on('error',reject);
  browser.stderr!.on('data',chunk=>{stderr+=chunk;const match=stderr.match(/DevTools listening on (ws:\/\/\S+)/);if(match){clearTimeout(timeout);resolve(match[1]);}});
 });
 const targets=await fetch(`http://${new URL(endpoint).host}/json/list`).then(r=>r.json()) as any[];
 socket=new WebSocket(targets.find(target=>target.type==='page').webSocketDebuggerUrl);
 await new Promise<void>((resolve,reject)=>{socket.onopen=()=>resolve();socket.onerror=()=>reject(new Error('CDP connection failed'));});
 socket.onmessage=event=>{
  const message=JSON.parse(String(event.data));
  if(message.method==='Runtime.exceptionThrown')errors.push(message.params.exceptionDetails.exception?.description??message.params.exceptionDetails.text);
  if(message.method==='Runtime.consoleAPICalled'&&message.params.type==='error')errors.push(message.params.args.map((arg:any)=>arg.value??arg.description).join(' '));
  if(message.method==='Network.loadingFailed')errors.push(message.params.errorText);
  const request=pending.get(message.id);if(!request)return;pending.delete(message.id);
  if(message.error)request.reject(new Error(message.error.message));else request.resolve(message.result);
 };
 await command('Runtime.enable');
 await command('Network.enable');
 const navigation=await command('Page.navigate',{url:`${server.resolvedUrls!.local[0]}tests/fixtures/map-canvas.html`});
 assert.equal(navigation.errorText,undefined);
 const deadline=Date.now()+15000;
 while(Date.now()<deadline){
  if(await evaluate('!!window.canvasProbe?.read().camera'))return;
  await new Promise(resolve=>setTimeout(resolve,25));
 }
 assert.fail(`Canvas did not mount: ${errors.join('\n')} ${await evaluate('location.href+document.body.innerHTML')}`);
}, {timeout:30000});
after(async()=>{
 socket?.close();
 if(browser&&!browser.killed){const exited=new Promise(resolve=>browser.once('exit',resolve));browser.kill();await exited;}
 await server?.close();
 if(profile)rmSync(profile,{recursive:true,force:true,maxRetries:20,retryDelay:100});
});

const mouse=(type:string,[x,y]:number[],buttons=1)=>command('Input.dispatchMouseEvent',{type,x,y,button:'left',buttons,clickCount:1});

test('playing keeps the GPU buffers and gathers the scans into one map',{skip:!chrome,timeout:15000},async()=>{
 const first=await evaluate('canvasProbe.present(0)');
 assert.equal(first.cells,2);
 const later=await evaluate('canvasProbe.present(1)');
 assert.equal(later.cells,4);
 assert.equal(later.creates,first.creates);assert.equal(later.deletes,0);
 assert.equal((await evaluate('canvasProbe.clear()')).cells,0);
 assert.deepEqual(errors,[]);
});

test('every view draws without errors',{skip:!chrome,timeout:15000},async()=>{
 await evaluate('canvasProbe.present(0)');
 for(const view of ['scan','drivable','moving','detail','height','objects'])for(const outlines of [true,false])await evaluate(`canvasProbe.set({view:"${view}",outlines:${outlines},rings:${outlines}})`);
 assert.deepEqual(errors,[]);
});

test('follow stays behind the vehicle; a click inspects, a drag takes over',{skip:!chrome,timeout:20000},async()=>{
 await evaluate('canvasProbe.clear()');await evaluate('canvasProbe.set({camera:"follow"})');
 for(let i=0;i<3;i++)await evaluate(`canvasProbe.present(${i})`);
 await evaluate('canvasProbe.settle(60)');
 const [x,height,z]=(await evaluate('canvasProbe.read()')).camera;
 assert.ok(x<-5&&height>3&&Math.abs(z)<.5,`not behind a vehicle driving along +x: ${[x,height,z]}`);
 const spot=await evaluate('canvasProbe.at(4.25,3.05,-1.9)');
 await mouse('mousePressed',spot);await mouse('mouseReleased',spot,0);await evaluate('canvasProbe.settle()');
 let now=await evaluate('canvasProbe.read()');
 assert.equal(now.mode,'follow');
 assert.ok(now.picked&&Math.abs(-now.picked.z-3.05)<.01,`picked ${now.picked}`);
 await mouse('mousePressed',[300,300]);await mouse('mouseMoved',[360,320]);await mouse('mouseReleased',[360,320],0);
 now=await evaluate('canvasProbe.settle().then(()=>canvasProbe.read())');
 assert.equal(now.mode,'free');
 assert.deepEqual(errors,[]);
});

test('a finished map plays every scan in order, and the camera glides between them',{skip:!chrome,timeout:20000},async()=>{
 await evaluate('canvasProbe.clear()');await evaluate('canvasProbe.set({camera:"follow",view:"objects"})');
 const {seen,steps}=await evaluate('canvasProbe.open(30,15)');
 assert.deepEqual(seen.slice(0,30),Array.from({length:30},(_,i)=>i));
 // Past the jump to the start and the first scans: every refresh moves on.
 const moving=steps.slice(20,-2),still=moving.filter((step:number)=>step<.02).length;
 assert.ok(still<=moving.length*.05,`${still} of ${moving.length} refreshes stood still`);
 await evaluate('canvasProbe.clear()');
 assert.deepEqual(errors,[]);
});
