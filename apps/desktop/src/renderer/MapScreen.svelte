<script lang="ts">
 import Icon from './Icon.svelte';
 import MapCanvas from './MapCanvas.svelte';
 import {duration,remaining,SENSOR_HZ} from './recording';
 import {RATES} from './player';
 import {profiles} from './profiles';
 import {css,frameTiming,isScale,legendShares,legends,views,type Spot,type View} from './views';
 import type {Session} from './session.svelte';
 let {session}=$props<{session:Session}>();
 const PANEL_PX=328;
 let view=$state<View>('objects'),camera=$state<'follow'|'top'|'free'>('follow');
 let spot=$state.raw<Spot|null>(null),now=$state(Date.now()),tuning=$state(false);
 const settings=session.settings;
 const cameras=[['follow','Follow'],['top','Top'],['free','Free']] as const;
 const meta=$derived(session.scene?.meta),recorded=$derived(meta?.recorded_telemetry);
 const timing=$derived(frameTiming(recorded));
 const build=$derived(session.status.auto_replay??{}),building=$derived(session.stage==='building');
 const left=$derived(building?remaining(build.done??0,build.frames??0,session.buildStart,now):null);
 const about=$derived(views.find(item=>item.id===view)!.about);
 const shares=$derived(session.scene?legendShares(view,session.scene.tally,session.scene.count):[]);
 const frames=$derived(session.status.frames??0),index=$derived(session.position);
 const share=(value:number)=>value===0?'0%':value<.01?'<1%':`${Math.round(value*100)}%`;
 const time=(ms:number)=>ms>=1000?`${(ms/1000).toFixed(1)} s`:`${Math.round(ms)} ms`;
 function show(next:View){view=next;if(next==='scan')spot=null;}
 function step(to:number){session.play(false);session.seek(Math.max(0,Math.min(frames-1,to)));}
 $effect(()=>{if(!building)return;const clock=setInterval(()=>{now=Date.now();},500);return()=>clearInterval(clock);});
 function keys(event:KeyboardEvent){
  if((event.target as HTMLElement).closest('input,select,button,textarea,dialog')||session.stage!=='ready')return;
  if(event.key===' '){event.preventDefault();session.play();}
  else if(event.key==='ArrowRight')step(index+1);
  else if(event.key==='ArrowLeft')step(index-1);
 }
</script>
<svelte:window onkeydown={keys}/>

<main>
 <MapCanvas player={session.player} {view} {camera} inset={PANEL_PX} selected={spot} outlines={settings.outlines} rings={settings.rings} sharpness={session.profile.sharpness} onCamera={value=>camera=value} onPick={value=>spot=value}/>
 <div class="scrim"></div>

 <div class="segments views" role="group" aria-label="What the map shows">
  {#each views as item}<button aria-pressed={view===item.id} onclick={()=>show(item.id)}>{item.name}</button>{/each}
 </div>
 {#if !session.scene}<p class="waiting"><Icon name="busy"/>Reading the first scan…</p>{/if}

 <aside class="panel">
  <section>
   <h2>{views.find(item=>item.id===view)?.name}</h2>
   {#if about}<p>{about}</p>{/if}
   {#if isScale(view)}
    <div class="scale" style:background={`linear-gradient(to right,${legends[view].map(entry=>css(entry.color)).join(',')})`}></div>
    <div class="ends">{#each legends[view] as entry}<span>{entry.name}</span>{/each}</div>
   {:else}
    <ul>
     {#each legends[view] as entry,i}
      {#if shares[i]>0||legends[view].length<5}<li><i style:background={css(entry.color)}></i>{entry.name}<b title="Share of the map cells on screen">{share(shares[i]??0)}</b></li>{/if}
     {/each}
    </ul>
   {/if}
  </section>

  {#if spot||view!=='scan'}<section>
   {#if spot}
    <h2 class="row">{spot.title}<button class="quiet icon" aria-label="Clear the selected spot" onclick={()=>spot=null}><Icon name="close" size={16}/></button></h2>
    <dl>{#each spot.facts as [name,value]}<div><dt>{name}</dt><dd>{value}</dd></div>{/each}</dl>
   {:else}
    <p>Click the map to inspect a spot.</p>
   {/if}
  </section>{/if}

  {#if recorded}
   <section>
    <dl>
     {#if timing}
      <div><dt>Time per frame</dt><dd>{time(timing.totalMs)}</dd></div>
      <div><dt>Keeps up with the sensor</dt><dd class:slow={timing.totalMs>1000/SENSOR_HZ}>{timing.totalMs<=1000/SENSOR_HZ?'Yes':'No'}</dd></div>
     {/if}
     <div><dt>Map in memory</dt><dd>{typeof recorded.logical_bytes==='number'?`${(recorded.logical_bytes/1048576).toFixed(0)} MB`:'–'}</dd></div>
     <div><dt>Map cells</dt><dd>{typeof recorded.active_cells==='number'?recorded.active_cells.toLocaleString():'–'}</dd></div>
    </dl>
    {#if timing}<details><summary>Where the time goes</summary><dl>{#each timing.stages as stage}<div><dt>{stage.name}</dt><dd>{time(stage.ms)}</dd></div>{/each}</dl></details>{/if}
   </section>
  {/if}
 </aside>

 <footer>
  <div class="panel dock">
   {#if building}
    <div class="build"><p aria-live="polite"><strong>Building the map</strong><span>Frame {build.done??0} of {build.frames??frames}{left!==null?`, about ${duration(left)} left`:''}</span></p>
    <progress max={build.frames??1} value={build.done??0} aria-label="Map building progress"></progress></div>
   {:else}
    <button class="primary icon play" disabled={session.stage!=='ready'} aria-label={session.running?'Pause':'Play'} onclick={()=>session.play()}><Icon name={session.running?'pause':'play'}/></button>
    <input class="timeline" type="range" aria-label="Frame" min="0" max={Math.max(0,frames-1)} value={index} disabled={session.stage!=='ready'} style:--done={`${frames>1?index/(frames-1)*100:0}%`} oninput={event=>session.seek(Number(event.currentTarget.value))}/>
    <span class="count">{index+1} / {frames}</span>
    <select aria-label="Playback rate" title="Scans shown per second" value={session.fps} disabled={session.stage!=='ready'} onchange={event=>{settings.fps=Number(event.currentTarget.value);session.adjust();}}>
     {#each RATES as rate}<option value={rate}>{rate} FPS</option>{/each}
    </select>
   {/if}
  </div>
  <div class="segments" role="group" aria-label="Camera">{#each cameras as [id,name]}<button aria-pressed={camera===id} onclick={()=>camera=id}>{name}</button>{/each}</div>
  <div class="tune">
   <button class="panel icon save" aria-label="Display settings" title="Display settings" aria-expanded={tuning} aria-controls="tuning" onclick={()=>tuning=!tuning}><Icon name="tune"/></button>
   {#if tuning}<div class="panel tuning" id="tuning">
    <label class="switch">Cell outlines<input type="checkbox" role="switch" bind:checked={settings.outlines} onchange={()=>session.adjust()}/></label>
    <label class="switch">Range rings<input type="checkbox" role="switch" bind:checked={settings.rings} onchange={()=>session.adjust()}/></label>
    <label>Quality<select value={settings.profile} onchange={event=>{settings.profile=event.currentTarget.value as typeof settings.profile;settings.fps=null;session.adjust();}}>
     <option value="auto">Automatic</option>{#each profiles as profile}<option value={profile.id}>{profile.name}</option>{/each}
    </select></label>
    <p>{settings.profile==='auto'?`${session.profile.name} suits this computer.`:`${session.profile.about}.`}{session.built&&session.profile.id!==session.built.profile?' Build again to apply it to the map itself.':''}</p>
   </div>{/if}
  </div>
  <button class="panel icon save" aria-label="Save an image of the map" title="Save image" onclick={()=>session.saveImage()}><Icon name="camera"/></button>
 </footer>
</main>

<style>
 main{position:absolute;inset:0;overflow:hidden}
 .scrim{position:absolute;inset:0;pointer-events:none;background:linear-gradient(to bottom,rgb(8 12 18/.75),transparent 150px),radial-gradient(ellipse at 45% 55%,transparent 55%,rgb(8 12 18/.55))}
 .views{position:absolute;left:24px;top:76px}
 .waiting{position:absolute;inset:0;margin:auto;width:max-content;height:max-content;display:flex;align-items:center;gap:10px;color:var(--muted)}
 aside{position:absolute;right:24px;top:76px;width:304px;max-height:calc(100% - 76px - 24px);overflow:auto}
 section{padding:18px 20px}
 section+section{border-top:1px solid var(--line)}
 h2{font-size:17px;letter-spacing:-.01em;margin-bottom:3px}
 h2.row{display:flex;justify-content:space-between;align-items:center;margin:-8px -10px 0 0}
 section>p{color:var(--muted);text-wrap:pretty}
 ul{margin:14px 0 0;padding:0;list-style:none;display:grid;gap:9px}
 li{display:flex;align-items:center;gap:11px;line-height:1.3}
 li i{flex:none;width:13px;height:13px;border-radius:4px}
 b{margin-left:auto;font-weight:500;color:var(--muted);font-variant-numeric:tabular-nums}
 .scale{height:8px;margin-top:16px;border-radius:4px}
 .ends{display:flex;justify-content:space-between;margin-top:7px;font-size:13px;color:var(--muted)}
 dl{margin:0;display:grid;gap:8px}
 h2+dl{margin-top:8px}
 dl div{display:flex;justify-content:space-between;gap:12px}
 dt{color:var(--muted)}
 dd{margin:0;font-weight:500;text-align:right;font-variant-numeric:tabular-nums}
 .slow{color:var(--danger)}
 details{margin-top:14px}
 summary{cursor:pointer;width:max-content;color:var(--muted);transition:color .18s}
 summary:hover{color:var(--ink)}
 details dl{margin-top:10px}
 footer{position:absolute;left:24px;right:352px;bottom:24px;display:flex;align-items:center;gap:10px}
 .dock{flex:1;min-width:0;display:flex;align-items:center;gap:16px;height:60px;padding:0 12px}
 .play{width:40px;height:40px;border-radius:50%}
 .timeline{flex:1;min-width:60px}
 .count{min-width:6ch;text-align:right;white-space:nowrap;color:var(--muted);font-variant-numeric:tabular-nums}
 select{height:36px;background-color:transparent;padding:0 26px 0 6px;background-position:right 6px center}
 .build{flex:1;padding:0 10px;display:grid;gap:9px}
 .build p{display:flex;justify-content:space-between;gap:16px;white-space:nowrap}
 .build strong{font-weight:600}
 .build span{color:var(--muted);font-variant-numeric:tabular-nums}
 .build progress{width:100%}
 footer .segments{height:60px;align-items:center;padding:0 8px;border-radius:16px}
 .tune{position:relative}
 .tuning{position:absolute;z-index:1;background:var(--panel);right:0;bottom:calc(100% + 10px);width:272px;padding:16px 18px;display:grid;gap:14px}
 .tuning label{display:flex;align-items:center;justify-content:space-between;gap:16px;min-height:28px;font-weight:500}
 .tuning label.switch{cursor:pointer}
 .tuning select{background-color:var(--raised);padding:0 30px 0 12px;background-position:right 12px center;font-weight:400}
 .tuning p{margin-top:-6px;font-size:13px;color:var(--muted);text-wrap:pretty}
 .save[aria-expanded=true]{background:var(--raised);color:var(--accent)}
 .save{height:60px;width:60px;border-radius:16px;background:rgb(14 20 27/.93)}
 @media (max-width:1080px){.dock{flex-basis:100%}footer{flex-wrap:wrap;justify-content:flex-end}footer .segments,.save{height:44px}.save{width:44px}}
 @media (max-width:820px){aside{top:auto;bottom:0;left:0;right:0;width:auto;max-height:34%;border-radius:16px 16px 0 0}footer{left:12px;right:12px;bottom:calc(34% + 12px)}.views{left:12px;right:12px;overflow:auto}.views button{flex:none}}
</style>
