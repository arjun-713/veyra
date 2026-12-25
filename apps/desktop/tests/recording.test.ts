import assert from 'node:assert/strict';
import {describe,test} from 'node:test';
import {networkDevice,profileOf,profiles,suited} from '../src/renderer/profiles.ts';
import {blocker,configuration,defaultChoice,duration,explainError,remaining,remember,scenes,unseen} from '../src/renderer/recording.ts';

const catalog=(extra={})=>({root:'/data',dataset:'generic',name:'pandaset',neural:{available:true,reason:null,unseen:['090','097']},
 sequences:[{id:'011',frames:80,labels:80},{id:'090',frames:80,labels:80},{id:'empty',frames:0,labels:0},{id:'raw',frames:10,labels:0}],...extra});

describe('opening a recording', () => {
 test('starts with the network on a scene it never trained on',()=>{
  assert.deepEqual(defaultChoice(catalog()),{scene:'090',neural:true,policy:'distance_lod'});
  assert.deepEqual(unseen(catalog()),['090']);
  assert.deepEqual(scenes(catalog()).map(scene=>scene.id),['011','090','raw'],'scenes without frames are not offered');
 });
 test('falls back to labels when the network cannot run',()=>{
  const without=catalog({neural:{available:false,reason:'PyTorch is not installed.'}});
  assert.deepEqual(defaultChoice(without),{scene:'011',neural:false,policy:'distance_lod'});
 });
 test('explains why a map cannot be built',()=>{
  assert.equal(blocker(catalog(),{scene:'011',neural:false,policy:'distance_lod'}),null);
  assert.match(blocker(catalog(),{scene:'raw',neural:false,policy:'distance_lod'})!,/neural network/);
  assert.match(blocker(catalog(),{scene:'gone',neural:true,policy:'distance_lod'})!,/scene/);
 });
 test('asks the runtime for the whole scene with the chosen source',()=>{
  const config=configuration(catalog(),{scene:'090',neural:true,policy:'utility_lod'},profileOf('quality'));
  assert.equal(config.pipeline.semantic.mode,'waffleiron');assert.equal(config.map.policy,'utility_lod');
  assert.equal(config.playback.full_sequence,true);assert.equal(config.sequence,'090');
  assert.equal(configuration(catalog(),{scene:'011',neural:false,policy:'uniform5'},profileOf('balanced')).pipeline.semantic.mode,'ground_truth');
 });
 test('a profile changes what the network sees, what is kept and how it plays',()=>{
  const asked=profiles.map(profile=>configuration(catalog(),{scene:'090',neural:true,policy:'distance_lod'},profile));
  assert.deepEqual(asked.map(config=>config.preset),['Quality','Balanced','Performance']);
  assert.deepEqual(asked.map(config=>config.pipeline.semantic.point_spacing_m),[.1,.2,.2]);
  for(const key of ['points','cells','window','sharpness','fps'] as const)assert.ok(profiles[0][key]>profiles[1][key]&&profiles[1][key]>profiles[2][key],key);
 });
 test('the profile follows what the runtime found, and the network says where it runs',()=>{
  const on=(computer:object)=>catalog({computer});
  assert.equal(suited(on({profile:'quality'})).id,'quality');
  assert.equal(suited(catalog()).id,'balanced','an unknown computer is not overloaded');
  assert.deepEqual(networkDevice(on({network:'cuda',gpu:'the NVIDIA RTX 4070 GPU'})),{text:'Runs on the NVIDIA RTX 4070 GPU',slow:false});
  assert.match(networkDevice(on({network:'cpu',gpu_unused:'NVIDIA RTX 4070'})).text,/RTX 4070 found.*PyTorch cannot use it/);
  assert.equal(networkDevice(on({network:'cpu'})).slow,true);
 });
 test('estimates time left only from observed progress',()=>{
  assert.equal(remaining(1,80,{done:0,at:0},5000),null);
  assert.equal(remaining(10,30,{done:0,at:0},20000),40);
  assert.equal(remaining(5,30,null,1),null);
  assert.equal(duration(59.6),'1 min 00 s');assert.equal(duration(0),'1 s');
 });
 test('remembers four recordings, newest first, each once',()=>{
  const item=(root:string)=>({root,dataset:'generic',name:'x'});
  let list=['a','b','c','d','e'].reduce((all,root)=>remember(all,item(root)),[] as ReturnType<typeof item>[]);
  assert.deepEqual(list.map(entry=>entry.root),['e','d','c','b']);
  list=remember(list,item('c'));assert.deepEqual(list.map(entry=>entry.root),['c','e','d','b']);
 });
 test('every error says what to do next',()=>{
  assert.match(explainError('No supported frames found').title,/No recording/);
  assert.match(explainError('something odd').action,/problem report/);
 });
});
