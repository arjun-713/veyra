<script lang="ts">
 // Browsers cannot hand a page a folder's path, so the localhost server lists
 // folders and this picks one. The desktop app uses the system dialog instead.
 import {onMount} from 'svelte';
 import Icon from './Icon.svelte';
 import type {Session} from './session.svelte';
 let {session,onclose}=$props<{session:Session;onclose:()=>void}>();
 const LAST='veyra.last-folder';
 let dialog:HTMLDialogElement;
 let place=$state<{path:string;parent:string|null;folders:string[];separator:string}|null>(null),typed=$state(''),problem=$state('');
 async function visit(path?:string){
  try{place=await session.folders(path);typed=place!.path;problem='';}
  catch{problem='That folder cannot be opened.';}
 }
 const child=(name:string)=>`${place!.path.replace(/[\\/]$/,'')}${place!.separator}${name}`;
 function choose(){
  try{localStorage.setItem(LAST,place!.parent??place!.path);}catch{/* only a convenience */}
  dialog.close();void session.inspect(typed);
 }
 onMount(()=>{
  dialog.showModal();
  let last:string|undefined;try{last=localStorage.getItem(LAST)??undefined;}catch{/* storage is off */}
  void visit(last).then(()=>{if(!place)void visit();});
 });
</script>

<dialog bind:this={dialog} {onclose} aria-labelledby="picker-title">
 <header><h2 id="picker-title">Open a recording folder</h2><button class="quiet icon" aria-label="Close" onclick={()=>dialog.close()}><Icon name="close"/></button></header>
 <form class="path" onsubmit={event=>{event.preventDefault();void visit(typed);}}>
  <button type="button" class="icon" aria-label="Go up one folder" disabled={!place?.parent} onclick={()=>visit(place!.parent!)}><Icon name="up"/></button>
  <input aria-label="Folder path" bind:value={typed} spellcheck="false" autocomplete="off"/>
  <button>Go</button>
 </form>
 {#if problem}<p class="problem" role="alert">{problem}</p>{/if}
 <ul>
  {#each place?.folders??[] as name (name)}<li><button class="quiet" onclick={()=>visit(child(name))}><Icon name="folder"/>{name}</button></li>
  {:else}<li class="none">{place?'No folders in here.':'Reading folders…'}</li>{/each}
 </ul>
 <footer><span></span><button class="primary" disabled={!place} onclick={choose}>Open this folder</button></footer>
</dialog>

<style>
 dialog{width:min(640px,calc(100vw - 48px));height:min(580px,calc(100vh - 48px));padding:0;border:0;border-radius:18px;color:var(--ink);background:var(--panel);box-shadow:var(--shadow);overflow:hidden}
 dialog[open]{display:flex;flex-direction:column}
 dialog::backdrop{background:rgb(4 7 11/.72)}
 header,footer{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:18px 22px}
 h2{font-size:19px;letter-spacing:-.01em}
 .path{display:flex;gap:8px;padding:0 22px 14px}
 input{flex:1;min-width:0}
 ul{flex:1;margin:0;padding:8px 12px;list-style:none;overflow:auto;border-block:1px solid var(--line);background:#0b1016}
 li button{width:100%;justify-content:flex-start;color:var(--ink)}
 .none{padding:10px;color:var(--muted)}
 .problem{padding:0 22px 14px;color:var(--danger)}
</style>
