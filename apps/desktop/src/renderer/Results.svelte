<script lang="ts">
 import Icon from './Icon.svelte';
 import {mebibytes,percent,qualityResourceRows,semanticQuality,storageComparison,timesSmaller} from './benchmark-report';
 import {duration,SENSOR_HZ} from './recording';
 import {policies,policyName} from './views';
 import type {Json} from '../core';
 import {profileOf} from './profiles';
 import type {Session} from './session.svelte';
 let {session}=$props<{session:Session}>();
 const BUDGET_MS=1000/SENSOR_HZ;
 const measurement=$derived(session.measurement),report=$derived(measurement.report as Json|null);
 const neural=$derived(session.built!.choice.neural),chosen=$derived(session.built!.choice.policy);
 const plan=$derived(session.plan);
 const rows=$derived(report?qualityResourceRows(report):[]),storage=$derived(report?storageComparison(report):[]);
 const quality=$derived(report?semanticQuality(report):null);
 const mine=$derived(rows.find(row=>row.policy===chosen)),stored=$derived(storage.find(row=>row.key===chosen));
 const dense=$derived(storage.find(row=>row.key==='dense_3d')),sparse=$derived(storage.find(row=>row.key==='sparse_3d'));
 const perception=$derived.by(()=>{const value=report?.shared_stage_latency_ns?.perception?.p50;return typeof value==='number'?value/1e6:null;});
 const total=$derived(perception!==null&&typeof mine?.mapP50Ms==='number'?perception+mine.mapP50Ms:null);
 // Only reports that kept their source frames measure these two.
 const retained=$derived(rows.some(row=>row.vehicleRetention!==null||row.pedestrianRetention!==null));
 const ms=(value:number|null|undefined)=>typeof value!=='number'?'–':value>=1000?`${(value/1000).toFixed(1)} s`:value<10?`${value.toFixed(1)} ms`:`${Math.round(value)} ms`;
 const size=(bytes:number|null|undefined)=>typeof bytes!=='number'?'not measured':bytes>=1e9?`${Math.round(bytes/1073741824).toLocaleString()} GB`:mebibytes(bytes,0);
 /** Side of a square drawn to scale against the full grid's, in percent. */
 const side=(bytes:number|null|undefined)=>typeof bytes==='number'&&dense?.bytes?Math.sqrt(bytes/dense.bytes)*100:null;
 const span=$derived(Math.max(total??0,BUDGET_MS*1.25));
 const progress=$derived.by(()=>{
  const step=measurement.progress;
  if(step?.phase==='staging')return {text:`Reading and analysing frame ${step.frame??0} of ${step.frames}`,done:(step.frame??0)/step.frames*.6};
  if(step?.phase==='policy')return {text:`Building the map with “${policyName(step.policy)}”`,done:.6+.4*((step.run??1)-1)/(step.runs??4)};
  if(step?.phase==='report')return {text:'Writing the results',done:.98};
  return {text:'Starting',done:0};
 });
 const measured=$derived.by(()=>{
  const from=report?.provenance,at=Date.parse(from?.timestamp_utc??'');
  return [Number.isFinite(at)?new Date(at).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}):null,from?.hardware?.processor].filter(Boolean).join(', on ');
 });
</script>

<main>
 <div class="page" class:start={!report}>
  {#if measurement.state==='running'}
   <h1>Measuring scene {session.built!.choice.scene}</h1>
   <p class="lead" aria-live="polite">{progress.text}</p>
   <progress max="1" value={progress.done} aria-label="Measurement progress"></progress>
   <button onclick={()=>session.cancelMeasure()}>Stop</button>
  {:else if !report}
   <h1>How good is this map?</h1>
   <p class="lead">Measure its memory, speed and accuracy.</p>
   <button class="primary large" disabled={session.stage!=='ready'} onclick={()=>session.measure()}>Measure this scene</button>
   <p class="note">{session.stage!=='ready'?'Available once the map is built.':neural?`About ${duration(plan.count*(profileOf(session.built!.profile).spacing_m<.2?2.3:1.6)+45)}`:'About a minute'}</p>
  {:else}
   <header>
    <div><h1>Results</h1><p class="note">{report.input_frames} frames of scene {report.sequence}{measured?`, measured ${measured}`:''}</p></div>
    <button onclick={()=>session.saveReport()}><Icon name="save"/>Save full report</button>
   </header>

   <section>
    <div class="say">
     <h2>Memory</h2>
     <p>{#if stored?.timesSmallerThanDense}{timesSmaller(stored.timesSmallerThanDense)} than a full 3D grid of the same area.{:else}This map takes {size(stored?.bytes)}.{/if}</p>
    </div>
    <div class="squares">
     {#if side(stored?.bytes)!==null}<div class="grid3d" role="img" aria-label={`Drawn to scale: the full 3D grid takes ${size(dense?.bytes)}, this map ${size(stored?.bytes)}`}><span>Full 3D grid<b>{size(dense?.bytes)}</b><small>calculated, never built</small></span><i style:width={`${side(stored?.bytes)}%`}></i><span class="tiny">This map<b>{size(stored?.bytes)}</b></span></div>{/if}
     <p class="note">Drawn to scale. A sparse 3D grid takes {size(sparse?.bytes)}, without objects or drivability.</p>
    </div>
   </section>

   <section>
    <div class="say">
     <h2>Speed</h2>
     <p>{#if total===null}Speed was not recorded.{:else if total<=BUDGET_MS}Keeps up with the sensor at {ms(total)} per frame.{:else}Too slow to run live on this computer: {ms(total)} per frame, against {BUDGET_MS} ms.{/if}</p>
    </div>
    {#if total!==null&&perception!==null}
     <div>
      <div class="time" role="img" aria-label={`${ms(perception)} to analyse and ${ms(mine?.mapP50Ms)} to update the map, against a ${BUDGET_MS} ms limit`}>
       <i class="analyse" style:width={`${perception/span*100}%`}></i><i class="update" style:width={`${(mine?.mapP50Ms??0)/span*100}%`}></i>
       <em style:left={`${BUDGET_MS/span*100}%`} class:flip={BUDGET_MS/span>.6}>{BUDGET_MS} ms limit</em>
      </div>
      <dl>
       <div><dt><i class="analyse"></i>{neural?'Recognise objects, ground and movement':'Find ground and movement'}</dt><dd>{ms(perception)}</dd></div>
       <div><dt><i class="update"></i>Update the map</dt><dd>{ms(mine?.mapP50Ms)}</dd></div>
      </dl>
     </div>
    {/if}
   </section>

   <section>
    <div class="say">
     <h2>Recognising objects</h2>
     {#if quality?.status==='measured'&&!quality.groundTruth}<p>{percent(quality.accuracy)} of points labelled correctly.</p>
     {:else if quality?.groundTruth}<p>Nothing to measure: this map uses the recording's own labels.</p>
     {:else}<p>Not measured: no labels to check against.</p>{/if}
    </div>
    {#if quality?.status==='measured'&&!quality.groundTruth}
     <div>
      <table class="bars">
       <thead><tr><th>Distance</th><th>Points labelled correctly</th><th class="n">mIoU</th></tr></thead>
       <tbody>{#each quality.bins.filter(bin=>bin.points) as bin}<tr><td>{bin.minM}{bin.maxM===null?' m +':`–${bin.maxM} m`}</td><td><div><span class="bar"><i style:width={`${(bin.accuracy??0)*100}%`}></i></span><b>{percent(bin.accuracy)}</b></div></td><td class="n">{bin.miou?.toFixed(2)??'–'}</td></tr>{/each}</tbody>
      </table>
     </div>
    {/if}
   </section>

   <section class="wide">
    <div class="say"><h2>Detail settings</h2><p>Compared with 5 cm everywhere, on the same frames.</p></div>
    <table>
     <thead><tr><th>Map detail</th><th class="n">Memory</th><th class="n">Map update</th><th class="n">Height within 10 cm</th>{#if retained}<th class="n">Vehicles kept</th><th class="n">People kept</th>{/if}</tr></thead>
     <tbody>
      {#each policies as policy}{@const row=rows.find(item=>item.policy===policy.id)}
       <tr class:mine={policy.id===chosen}><td>{policy.name}{#if policy.id===chosen}<small>this map</small>{/if}</td><td class="n">{size(row?.logicalBytes)}</td><td class="n">{ms(row?.mapP50Ms)}</td><td class="n">{percent(row?.heightAccuracy10??null,0)}</td>{#if retained}<td class="n">{percent(row?.vehicleRetention??null,0)}</td><td class="n">{percent(row?.pedestrianRetention??null,0)}</td>{/if}</tr>
      {/each}
     </tbody>
    </table>
   </section>
  {/if}
 </div>
</main>

<style>
 main{position:absolute;inset:72px 0 0;overflow:auto}
 .page{max-width:1120px;margin:0 auto;padding:56px 40px 96px}
 .start{max-width:720px;padding-top:16vh}
 .start .lead{margin-bottom:30px}
 h1{font-size:clamp(30px,3.4vw,44px);letter-spacing:-.03em;line-height:1.1}
 .lead{max-width:58ch;margin:18px 0 30px;font-size:18px;line-height:1.55;color:#c9d5df;text-wrap:pretty}
 .note{margin-top:14px;font-size:13px;color:var(--muted);max-width:68ch;text-wrap:pretty}
 header{display:flex;justify-content:space-between;align-items:flex-start;gap:24px}
 header .note{margin-top:10px;font-size:14px}
 section{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,8fr);gap:24px 64px;margin-top:72px;align-items:start}
 section.wide{grid-template-columns:1fr}
 h2{font-size:22px;letter-spacing:-.018em}
 .say p{margin-top:8px;font-size:17px;line-height:1.5;color:#c9d5df;max-width:40ch;text-wrap:pretty}
 .wide .say p{max-width:none}
 .grid3d{position:relative;width:min(100%,380px);aspect-ratio:1;border-radius:14px;background:repeating-linear-gradient(0deg,#1d2834 0 1px,transparent 1px 12px),repeating-linear-gradient(90deg,#1d2834 0 1px,transparent 1px 12px),#121a23}
 .grid3d>i{position:absolute;left:0;bottom:0;aspect-ratio:1;min-width:3px;background:var(--accent);border-radius:1px}
 .grid3d>span{position:absolute;left:22px;top:18px;color:var(--muted)}
 .grid3d b{display:block;font-size:26px;font-weight:600;letter-spacing:-.02em;color:var(--ink)}
 .grid3d .tiny{left:22px;top:auto;bottom:14px}
 .grid3d .tiny b{color:var(--accent)}
 small{font-size:13px;font-weight:400;color:var(--muted)}
 .time{position:relative;display:flex;gap:2px;height:28px;margin-top:30px;border-radius:6px;background:#121a23}
 .time>i{border-radius:4px;min-width:2px}
 .analyse{background:#4a90f0}.update{background:var(--accent)}
 .time em{position:absolute;top:-26px;bottom:-6px;padding-left:8px;border-left:2px solid var(--ink);font-style:normal;font-size:13px;line-height:1.2;white-space:nowrap}
 .time .flip{transform:translateX(-100%);padding:0 8px 0 0;border-left:0;border-right:2px solid var(--ink)}
 dl{margin:20px 0 0;display:grid;gap:9px}
 dl div{display:flex;justify-content:space-between}
 dt{display:flex;align-items:center;gap:10px;color:#c9d5df}
 dt i{width:13px;height:13px;border-radius:4px}
 dd{margin:0;font-weight:600;font-variant-numeric:tabular-nums}
 table{width:100%;border-collapse:collapse}
 th{padding:0 18px 10px 0;text-align:left;font-weight:400;font-size:13px;color:var(--muted);vertical-align:bottom}
 td{padding:13px 18px 13px 0;border-top:1px solid var(--line)}
 :is(th,td):last-child{padding-right:0}
 .n{text-align:right;font-variant-numeric:tabular-nums}
 td.n{white-space:nowrap}
 .mine td{font-weight:600;color:var(--accent)}
 .mine small{margin-left:10px}
 .bars td div{display:flex;align-items:center;gap:14px}
 .bars td:first-child{white-space:nowrap;font-variant-numeric:tabular-nums}
 .bar{flex:1;height:12px;border-radius:4px;background:#121a23}
 .bar i{display:block;height:100%;border-radius:4px;background:var(--accent)}
 .bars b{min-width:6ch;font-weight:600;text-align:right;font-variant-numeric:tabular-nums}
 progress{width:100%;margin:0 0 28px}
 @media (max-width:860px){section{grid-template-columns:1fr}.wide{overflow-x:auto}}
</style>
