<script lang="ts">
 import Icon from './Icon.svelte';
 import FolderPicker from './FolderPicker.svelte';
 import picture from '../assets/map.webp';
 import {blocker,formats,hasLabels,recordingName,scenes,unseen,type Recent} from './recording';
 import {networkDevice,profiles,suited} from './profiles';
 import {policies} from './views';
 import type {Session} from './session.svelte';
 let {session,onbuilt,onback}=$props<{session:Session;onbuilt:()=>void;onback:(()=>void)|null}>();
 let picking=$state(false);
 const catalog=$derived(session.catalog),fair=$derived(unseen(catalog)),device=$derived(networkDevice(catalog)),settings=session.settings;
 const problem=$derived(catalog?.dataset?blocker(catalog,session.choice):null);
 const opening=$derived(session.stage==='opening');
 const folderName=(path:string)=>path.split(/[\\/]/).filter(Boolean).slice(-2).join(' / ');
 function browse(){if(session.canBrowse)picking=true;else void session.chooseFolder();}
 async function build(){if(await session.build())onbuilt();}
 const reopen=(item:Recent)=>session.inspect(item.root,item.dataset);
</script>

<main>
 <img class="backdrop" src={picture} alt=""/>
 {#if !catalog}
  <section class="welcome">
   <h1>Turn LiDAR recordings into maps a vehicle can drive by</h1>
   <p>See where to go, what is in the way and what is moving.</p>
   <div class="start">
    <button class="primary large" disabled={session.busy} onclick={browse}><Icon name={session.busy?'busy':'folder'} size={20}/>Open a recording</button>
    {#each session.recents as item (item.root)}<button class="large recent" disabled={session.busy} title={item.root} onclick={()=>reopen(item)}><span>{recordingName(item.name)}<small>{folderName(item.root)}</small></span></button>{/each}
   </div>
  </section>
 {:else}
  <section class="panel form">
   {#if !catalog.dataset}
    <h1>Which format is this?</h1>
    <div class="stack">{#each formats.filter(([id])=>catalog.candidates.includes(id)) as [id,name]}<button disabled={session.busy} onclick={()=>session.inspect(catalog.root,id)}>{name}</button>{/each}</div>
    <button class="link" onclick={browse}>Choose another folder</button>
   {:else}
    <div class="fields">
     <h1>{recordingName(catalog.name)}</h1>
     <p class="source"><span title={catalog.root}>{folderName(catalog.root)}</span><button class="link" disabled={session.busy} onclick={browse}>Open another</button></p>

     <fieldset disabled={session.busy}>
      <legend>Scene</legend>
      <div class="scenes">
       {#each scenes(catalog) as scene (scene.id)}<label title={`${scene.frames} frames`}><input type="radio" name="scene" value={scene.id} bind:group={session.choice.scene}/><span>{scene.id}</span></label>{/each}
      </div>
      {#if session.choice.neural&&fair.length}<p class="hint">New to the network: {fair.join(', ')}</p>{/if}
     </fieldset>

     <fieldset disabled={session.busy}>
      <legend>Recognise objects with</legend>
      <div class="options">
       <label class:off={!catalog.neural?.available}><input type="radio" name="source" value={true} disabled={!catalog.neural?.available} bind:group={session.choice.neural}/><span><strong>Neural network</strong><small class:warn={catalog.neural?.available&&device.slow}>{catalog.neural?.available?device.text:catalog.neural?.reason??'Not available for this recording.'}</small></span></label>
       <label class:off={!hasLabels(catalog,session.choice.scene)}><input type="radio" name="source" value={false} disabled={!hasLabels(catalog,session.choice.scene)} bind:group={session.choice.neural}/><span><strong>The recording's own labels</strong><small>{hasLabels(catalog,session.choice.scene)?'Fast, drawn by people':'None in this scene'}</small></span></label>
      </div>
     </fieldset>

     <fieldset disabled={session.busy}>
      <legend id="quality">Quality</legend>
      <select aria-labelledby="quality" value={settings.profile} onchange={event=>{settings.profile=event.currentTarget.value as typeof settings.profile;settings.fps=null;session.adjust();}}>
       <option value="auto">Automatic ({suited(catalog).name})</option>{#each profiles as profile}<option value={profile.id}>{profile.name}</option>{/each}
      </select>
      <p class="hint">{session.profile.about}</p>
     </fieldset>

     <fieldset disabled={session.busy}>
      <legend id="detail">Map detail</legend>
      <select aria-labelledby="detail" bind:value={session.choice.policy}>{#each policies as policy}<option value={policy.id}>{policy.name}</option>{/each}</select>
      <p class="hint">{policies.find(policy=>policy.id===session.choice.policy)?.about}</p>
     </fieldset>
    </div>
    <div class="go">
     {#if problem}<p class="hint">{problem}</p>{/if}
     <button class="primary large" disabled={session.busy||!!problem} onclick={build}>{#if opening}<Icon name="busy"/>{session.choice.neural?'Starting the network':'Opening the scene'}{:else}Build the map{/if}</button>
     {#if onback}<button class="quiet" disabled={session.busy} onclick={onback}>Back to the current map</button>{/if}
    </div>
   {/if}
  </section>
 {/if}
</main>
{#if picking}<FolderPicker {session} onclose={()=>picking=false}/>{/if}

<style>
 main{position:absolute;inset:0;overflow:hidden}
 .backdrop{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;mask-image:linear-gradient(98deg,rgb(0 0 0/.1) 14%,rgb(0 0 0/.4) 40%,#000 60%)}
 .welcome{position:absolute;left:clamp(24px,5vw,88px);bottom:clamp(56px,11vh,120px);max-width:min(680px,calc(100% - 48px))}
 .welcome h1{font-size:clamp(36px,4.5vw,66px);line-height:1.04;letter-spacing:-.036em}
 .welcome>p{max-width:54ch;margin:22px 0 32px;font-size:18px;line-height:1.55;color:#c9d5df;text-wrap:pretty}
 .start{display:flex;flex-wrap:wrap;gap:10px}
 .recent{background:rgb(26 35 46/.9);text-align:left;font-size:15px;line-height:1.25}
 .hint{margin-top:9px;font-size:13px;color:var(--muted);text-wrap:pretty}
 .form{position:absolute;left:24px;top:76px;width:min(420px,calc(100% - 48px));max-height:calc(100% - 100px);display:flex;flex-direction:column;overflow:auto;background:rgb(14 20 27/.96)}
 .form>:is(h1,.hint,.stack,.link){margin:24px 24px 0}
 .form>.link{margin-bottom:24px;align-self:flex-start}
 .fields{flex:0 1 auto;min-height:0;overflow:auto;padding:24px}
 .form h1{font-size:26px;letter-spacing:-.02em}
 .source{display:flex;gap:12px;justify-content:space-between;margin-top:4px;color:var(--muted)}
 fieldset{margin:24px 0 0;padding:0;border:0;min-width:0}
 legend{padding:0;margin-bottom:9px;font-weight:600}
 .scenes{display:grid;grid-template-columns:repeat(auto-fill,minmax(64px,1fr));gap:8px;max-height:160px;overflow:auto;padding:3px;margin:-3px}
 .scenes label{position:relative}
 .scenes input{position:absolute;opacity:0;inset:0;margin:0;cursor:pointer}
 .scenes span{display:grid;place-items:center;height:40px;border-radius:10px;background:var(--raised);font-weight:500;font-variant-numeric:tabular-nums;transition:background .18s,color .18s}
 .scenes label:hover span{background:var(--hover)}
 .scenes input:checked+span{background:var(--ink);color:#0b1117;font-weight:600}
 .scenes input:focus-visible+span{outline:2px solid var(--accent);outline-offset:2px}
 .options{border-radius:12px;background:var(--raised);overflow:hidden}
 .options label{display:flex;gap:13px;padding:13px 15px;cursor:pointer;transition:background .18s}
 .options label:hover:not(.off){background:var(--hover)}
 .options label+label{border-top:1px solid var(--line)}
 .options input{width:18px;height:18px;flex:none;margin:2px 0 0}
 .options .off{cursor:default}
 .off strong{color:var(--muted)}
 strong{font-weight:600}
 small{display:block;margin-top:1px;font-size:13px;font-weight:400;color:var(--muted);text-wrap:pretty}
 .warn{color:var(--danger)}
 fieldset select{width:100%}
 .stack{display:grid;gap:8px}
 .go{flex:none;display:grid;gap:8px;padding:16px 24px 20px;border-top:1px solid var(--line)}
 .go .hint{margin:0}
</style>
