<script lang="ts">
 import {onMount} from 'svelte';
 import logo from '../assets/veyra-logo.png';
 import Icon from './Icon.svelte';
 import MapScreen from './MapScreen.svelte';
 import Results from './Results.svelte';
 import Setup from './Setup.svelte';
 import {explainError,recordingName} from './recording';
 import {Session} from './session.svelte';

 const session=new Session(window.veyra!);
 let screen=$state<'setup'|'map'|'results'>('setup');
 const built=$derived(session.built),problem=$derived(session.error?explainError(session.error):null);
 // A build that fails after the map opened returns to the form with its reason.
 $effect(()=>{if(session.stage==='setup')screen='setup';});
 onMount(()=>session.connect(()=>screen='map'));
</script>

<header class:over={screen!=='results'}>
 <span class="brand"><img src={logo} alt=""/>Veyra</span>
 {#if built&&screen!=='setup'}
  <button class="recording quiet" title="Open another recording or change how the map is built" onclick={()=>screen='setup'}>
   <strong>{recordingName(built.catalog.name)} {built.choice.scene}</strong>
   <span>{built.choice.neural?'Neural network':"Recording's labels"}</span>
   <em>Change</em>
  </button>
  <nav class="segments" aria-label="Screens">
   <button aria-current={screen==='map'?'page':undefined} onclick={()=>screen='map'}>Map</button>
   <button aria-current={screen==='results'?'page':undefined} onclick={()=>screen='results'}>Results</button>
  </nav>
 {/if}
</header>

{#if problem}
 <div class="problem" role="alert">
  <div><strong>{problem.title}</strong><p>{problem.action}</p><details><summary>Technical detail</summary><code>{session.error}</code></details><button class="link" onclick={()=>session.saveProblem()}>Save a problem report</button></div>
  <button class="quiet icon" aria-label="Dismiss" onclick={()=>session.error=''}><Icon name="close"/></button>
 </div>
{/if}

{#if screen==='setup'}<Setup {session} onbuilt={()=>screen='map'} onback={built&&session.stage!=='setup'?()=>screen='map':null}/>
{:else if screen==='map'}<MapScreen {session}/>
{:else}<Results {session}/>{/if}

<style>
 header{position:absolute;inset:0 0 auto;z-index:3;display:flex;align-items:center;gap:14px;height:72px;padding:0 24px;pointer-events:none}
 header>*{pointer-events:auto}
 header:not(.over){background:var(--night);box-shadow:0 1px var(--line)}
 .brand{display:flex;align-items:center;gap:10px;font-size:18px;font-weight:600;letter-spacing:-.01em}
 .brand img{width:34px;height:34px}
 .recording{gap:12px;min-width:0;font-weight:400;background:rgb(14 20 27/.8)}
 .recording span{color:var(--muted);white-space:nowrap}
 .recording strong{font-weight:600;white-space:nowrap}
 em{font-style:normal;color:var(--accent)}
 nav{margin-left:auto}
 .problem{position:absolute;top:80px;left:50%;z-index:5;transform:translateX(-50%);display:flex;align-items:flex-start;gap:20px;width:max-content;max-width:min(560px,calc(100% - 48px));padding:16px 12px 18px 20px;border-radius:14px;background:var(--danger-sheet);box-shadow:var(--shadow)}
 .problem>div{min-width:0}
 .problem strong{font-weight:600;color:var(--danger)}
 details{margin:6px 0 10px;color:#d5b5ae}summary{cursor:pointer;width:max-content}
 code{display:block;margin-top:6px;max-height:140px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:12.5px/1.5 ui-monospace,Menlo,Consolas,monospace}
 @media (max-width:820px){.recording span{display:none}header{padding:0 16px}}
</style>
