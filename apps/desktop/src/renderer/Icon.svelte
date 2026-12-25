<script lang="ts">
 let {name,size=18}=$props<{name:keyof typeof paths;size?:number}>();
 const paths={
  folder:'M3 7V5h6l2 2h10v12H3V7Z',up:'M12 19V5m-6 6 6-6 6 6',play:'M8 5v14l11-7L8 5Z',pause:'M8 5v14M16 5v14',
  close:'m6 6 12 12M6 18 18 6',camera:'M3 8h4l2-3h6l2 3h4v11H3V8Zm9 2a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7',
  tune:'M4 7h9m5 0h2M4 17h2m5 0h9M13 7a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0ZM6 17a2.5 2.5 0 1 0 5 0 2.5 2.5 0 0 0-5 0Z',
  busy:'M21 12a9 9 0 1 1-9-9',save:'M12 4v11m-4-4 4 4 4-4M5 20h14',back:'M19 12H5m6-6-6 6 6 6',
 } as const;
</script>
<svg class:spin={name==='busy'} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d={paths[name as keyof typeof paths]}/></svg>
<style>
 svg{flex:none}
 .spin{animation:spin 1s linear infinite}
 @keyframes spin{to{transform:rotate(1turn)}}
</style>
