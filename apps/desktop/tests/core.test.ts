import assert from 'node:assert/strict';
import {describe,test} from 'node:test';
import {FrameDecoder, isSupportedDataset, validateCommand, RollingTelemetry, validateVisualization} from '../src/core.ts';
import {safeLocale} from '../src/locale.ts';
import {acceptFrame} from '../src/renderer/session.ts';
import {qualityResourceRows} from '../src/renderer/benchmark-report.ts';

describe('core', () => {
  test('rejects arbitrary commands, traversal capabilities, and invalid numeric controls', () => {
    for (const [command,args] of [['exec',{shell:'touch x'}],['seek',{index:-1}],['speed',{speed:Infinity}],['policy',{policy:'unsafe'}],['start',{executable:'/tmp/evil'}]]) {
      assert.throws(() => validateCommand(command, args));
    }
    assert.deepEqual(validateCommand('seek',{index:12}),{command:'seek',args:{index:12}});
    assert.deepEqual(validateCommand('governor',{mode:'conserve'}),{command:'governor',args:{mode:'conserve'}});
    assert.deepEqual(validateCommand('layer',{layer:'lod'}),{command:'layer',args:{layer:'lod'}});
    assert.deepEqual(validateCommand('validation',{}),{command:'validation',args:{}});
    assert.throws(()=>validateCommand('layer',{layer:'../../etc'}));
    assert.throws(()=>validateCommand('governor',{mode:'shell'}));
  });

  test('benchmark requests carry frames, warm-up and repetitions; cancel takes no fields', () => {
    const args={dataset:'semanticposs',sequence:'00',count:110,warmup_frames:10,repetitions:3};
    assert.deepEqual(validateCommand('benchmark',args),{command:'benchmark',args});
    assert.deepEqual(validateCommand('benchmark_cancel',{}),{command:'benchmark_cancel',args:{}});
    assert.throws(()=>validateCommand('benchmark_cancel',{force:true}));
    assert.throws(()=>validateCommand('benchmark',{count:1.5}));
    assert.throws(()=>validateCommand('benchmark',{repetitions:-1}));
  });

  test('decodes split and concatenated frames without trusting unbounded lengths', () => {
    const meta = Buffer.from('{"type":"status","state":"ready"}');
    const wire = Buffer.alloc(16 + meta.length); wire.write('VYRA'); wire.writeUInt16LE(1,4); wire.writeUInt16LE(1,6); wire.writeUInt32LE(meta.length,8); meta.copy(wire,16);
    const decoder = new FrameDecoder();
    assert.equal(decoder.push(wire.subarray(0,13)).length,0);
    assert.equal(decoder.push(Buffer.concat([wire.subarray(13),wire])).length,2);
    const bad = Buffer.from(wire.subarray(0,16)); bad.writeUInt32LE(0xffffffff,12);
    assert.throws(() => new FrameDecoder().push(bad), /limit/);
  });

  test('rolling history evicts old samples and preserves unavailable measurements', () => {
    const ring = new RollingTelemetry(2);
    ring.push({timestamp:1,fps:4}); ring.push({timestamp:2,fps:null}); ring.push({timestamp:3,fps:6});
    assert.deepEqual(ring.values().map(x=>x.timestamp),[2,3]);
    assert.deepEqual(ring.series('fps'),[null,6]);
  });

  test('visualization rejects out-of-bounds sections and invalid strides', () => {
    validateVisualization({points:{count:1,offset:0,stride:68},cells:{count:1,offset:68,stride:36}},new Uint8Array(104));
    assert.throws(()=>validateVisualization({points:{count:2,offset:0,stride:68},cells:{count:0,offset:136,stride:36}},new Uint8Array(68)), /bounds/);
    assert.throws(()=>validateVisualization({points:{count:1,offset:0,stride:32},cells:{count:0,offset:68,stride:36}},new Uint8Array(68)), /stride/);
  });

  test('desktop accepts every dataset adapter exposed by the runtime',()=>{
   for(const dataset of ['generic','semanticposs','semantickitti','rellis3d'])assert.equal(isSupportedDataset(dataset),true);
   assert.equal(isSupportedDataset('../dataset'),false);
  });



  test('visualization accepts v3 evidence cell rows while keeping v2 decodable', () => {
    validateVisualization({points:{count:1,offset:0,stride:68},cells:{count:1,offset:68,stride:68}},new Uint8Array(136));
    validateVisualization({points:{count:1,offset:0,stride:68},cells:{count:1,offset:68,stride:36}},new Uint8Array(104));
    assert.throws(()=>validateVisualization({points:{count:1,offset:0,stride:68},cells:{count:1,offset:68,stride:40}},new Uint8Array(108)), /stride/);
  });

  test('optional physical layer sections must match cells and stay inside the payload', () => {
    const base={points:{count:0,offset:0,stride:68},cells:{count:1,offset:0,stride:68}};
    const section={version:1,count:1,offset:68,stride:60};
    validateVisualization({...base,physical_layers:section},new Uint8Array(128));
    for(const invalid of [{...section,count:2},{...section,offset:0},{...section,stride:64},{...section,version:2}]){
      assert.throws(()=>validateVisualization({...base,physical_layers:invalid},new Uint8Array(128)));
    }
    assert.throws(()=>validateVisualization({...base,physical_layers:section},new Uint8Array(127)));
  });
});

describe('session', () => {
  test('comparison reads measured memory and quality from the real report envelope',()=>{
   const uniform5={aggregate:{final_leaves_per_level:{'0':2,'1':3},quality:[{elevation_vs_fine_reference:{rmse_m:0.125}}]},runs:[{metrics:{memory:{logical_map_bytes:4096}}}]};
   const [row]=qualityResourceRows({schema_version:2,policies:{uniform5}});
   assert.equal(row.logicalBytes,4096);
   assert.equal(row.activeCells,5);
   assert.equal(row.rmseM,0.125);
   assert.equal(qualityResourceRows({schema_version:2,policies:{uniform5:{}}})[0].activeCells,null);
  });
  test('frame acceptance rejects an overlapping binary layout',()=>{
   const frame={metadata:{schema_version:3,generation:1,index:0,points:{offset:0,count:1,stride:68},cells:{offset:0,count:1,stride:68}},payload:new Uint8Array(136)};
   assert.throws(()=>acceptFrame(frame,null),/overlap/);
  });
  test('frame acceptance validates bytes and allows backward seek with a newer generation',()=>{
   const metadata={schema_version:3,generation:2,index:1,points:{offset:0,count:1,stride:68},cells:{offset:68,count:0,stride:68}};
   const next={metadata,payload:new Uint8Array(68)};
   assert.equal(acceptFrame(next,{metadata:{generation:1,index:99},payload:new Uint8Array()}),true);
   assert.equal(acceptFrame(next,{metadata:{generation:3,index:1},payload:new Uint8Array()}),false);
   assert.throws(()=>acceptFrame({...next,payload:new Uint8Array(4)},null),/bounds/);
  });
  test('visualization accepts schema v3 evidence frames and still rejects unknown versions',()=>{
    const v3={metadata:{schema_version:3,generation:2,index:1,points:{offset:0,count:1,stride:68},cells:{offset:68,count:0,stride:68}},payload:new Uint8Array(68)};
    assert.equal(acceptFrame(v3 as any,null),true);
    const bad={metadata:{schema_version:9,generation:1,index:0,points:{offset:0,count:0,stride:68},cells:{offset:0,count:0,stride:68}},payload:new Uint8Array(0)};
    assert.throws(()=>acceptFrame(bad as any,null),/different versions/);
  });
});

describe('locale', () => {
  test('locale inputs normalize to valid browser tags',()=>{
   for(const [input,expected] of [['C','en-US'],['en-IN','en-IN'],['not a locale','en-US']] as const)assert.equal(safeLocale(input),expected,String(input));
  });
});
