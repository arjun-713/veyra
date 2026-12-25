<script lang="ts">
 import {onMount} from 'svelte';
 import MapCanvas from './MapCanvas.svelte';import Chart from './Chart.svelte';import Dashboard from './Dashboard.svelte';import TelemetrySummary from './TelemetrySummary.svelte';import ComparisonEvidence from './ComparisonEvidence.svelte';import Icon from './Icon.svelte';import SessionSetup from './SessionSetup.svelte';import {errorRecovery,runtimeLabel,sessionActive} from './setup';import {defaultSessionConfig, MOTION_FEATURE_ENABLED, FIRST_CPU_SAMPLE_NOTE, formatRenderAge, gateStatistic, inputTargetFps,measurementDisplay,isRenderStale,layerUnavailable,mapActivity,MEMORY_DOMAIN_NOTE,MIN_SAMPLES,perceptionStages,processingDisplay,lastMeasuredPrefix,profileConfig,recordEvent,telemetryConfiguredHz,GLOSSARY,inspectorRows,semanticName,traversabilityLabel,motionLabel,classNames,semanticDisplay,type DashboardEvent} from './dashboard';
 import {semanticRGB,cssRGB} from './colors';
 import {LiveTelemetryHistory,replayChartSample,telemetryChartSample,type LiveTelemetrySample} from './live-telemetry';
 import veyraLogo from '../assets/veyra-logo.png';
 import {policies,decodePhysicalLayers,type Json,type WireFrame} from '../core';import {nativeRuntimeUnavailableMessage} from '../api';
 import {acceptBenchmarkReport,benchmarkCacheInfo,benchmarkLifecycle,benchmarkPlan,benchmarkProgressText,benchmarkSequenceFrames,cachedReportLabel,elapsedText,millis,qualityResourceRows,type AcceptedReport} from './benchmark-report';
 import {acceptFrame,canPlayback,diagnosticMessage,formatTelemetryAge,telemetryFreshness,mergeSessionStatus,validationOutcome} from './session';
 import {policyReplayPath,resolveReplayFps,smoothReplayPath} from './replay-clock';
 import {PlaybackControl} from './playback-control';
 import {replayControl,sessionLabel} from './overview-replay';
 import {cellSelectionLabel} from './dashboard';
 import CellAnatomy from './CellAnatomy.svelte';
 import {cellAnatomy} from './cell-anatomy';
 import {bandLabels,cellRangeM,explainResolution,levelFromSize,parsePolicyDescriptor} from './cell-explain';
import {findCellInPayload,inspectorFromRow,readCellRow} from './cell-lookup';
import {compactRecorded,formatRecorded,replayPolicyName} from './replay-metrics';
 import {enterJudgeView,exitJudgeView,initialJudgeView} from './judge-view';
 let workspace=$state('Dashboard'),status=$state<Json>({state:'unconfigured',index:0,frames:0,policy:'distance_lod',speed:1}),telemetry=$state<Json>({}),desktop=$state<Json>({}),render=$state<Json>({}),info=$state<Json>({});
 let frame=$state.raw<WireFrame|null>(null),samples=$state<LiveTelemetrySample[]>([]),error=$state(''),notice=$state(''),busy=$state(false),catalog=$state<Json|null>(null),inspector=$state<Json|null>(null),replayTelemetry=$state<Json|null>(null);
 const telemetryHistory=new LiveTelemetryHistory();
 // Live and RECORDED replay samples never share one chart history.
 let chartSource:'live'|'replay'|null=null,replayOrigin:number|null=null;
 function setChartSource(source:'live'|'replay'){if(chartSource===source)return;chartSource=source;replayOrigin=null;telemetryHistory.reset();samples=[];}
 let dataset=$state('auto'),sequence=$state(''),config=$state<Json>(defaultSessionConfig());
 let configText=$state(''),mode=$state('semantic'),showPoints=$state(true),showCells=$state(true),boundaries=$state(false),view=$state('orbit'),follow=$state(false),accumulate=$state(20),seekIndex=$state(0),preset=$state('LowResource'),viewMode=$state('both'),showRings=$state(false);
 function setViewMode(next:string){viewMode=next;showPoints=next!=='map';showCells=next!=='raw';}
 // Judge / Foveation View: one-click preset over the live Viewer. Entering
 // snapshots display state; exiting restores it, never corrupting normal use.
 let judge=$state(initialJudgeView());
 let selectedCell=$state<{x:number;y:number;z:number;size:number}|null>(null);
 function displaySnapshot(){return {viewMode,view,follow,mode,boundaries,showRings};}
 function applyDisplay(state:{viewMode:string;view:string;follow:boolean;mode:string;boundaries:boolean;showRings:boolean}){setViewMode(state.viewMode);view=state.view;follow=state.follow;setLayerSilent(state.mode);boundaries=state.boundaries;showRings=state.showRings;}
 function toggleJudgeView(){if(judge.active){const next=exitJudgeView(judge,{viewMode:'both',view:'orbit',follow:false,mode:'semantic',boundaries:false,showRings:false});judge=next.session;applyDisplay(next.state);}else{const next=enterJudgeView(displaySnapshot(),judge);judge=next.session;applyDisplay(next.state);workspace='Map';}}
 function setLayerSilent(layer:string){mode=layer;}
 function clearSelection(){inspector=null;selectedCell=null;}
 // Keep a live selection synchronized with playback: re-resolve the same
 // world cell in each new frame from current payload data. If the cell is
 // gone (evicted, merged away, expired budget) the selection clears with
 // an explicit message — stale evidence never lingers on screen.
 function refreshSelection(){
  if(!inspector||!selectedCell||!frame)return;
  const meta=frame.metadata;
  const index=findCellInPayload(frame.payload,meta.cells,selectedCell.x,selectedCell.y,selectedCell.size);
  if(index===null){clearSelection();notice='Selected cell is no longer active.';return;}
  const row=readCellRow(frame.payload,meta.cells,index);
  if(!row){clearSelection();notice='Selected cell is no longer active.';return;}
  const inspected=inspectorFromRow(row);
  handleInspect({...inspected,physical_layers:decodePhysicalLayers(frame,index)});
 }
 function handleInspect(value:Json|null){
  inspector=value;
  if(value&&typeof value.x==='number'&&typeof value.y==='number'&&typeof value.resolution==='number'&&Number.isFinite(value.x)&&Number.isFinite(value.y)&&Number.isFinite(value.resolution)&&value.resolution>0){
   selectedCell={x:value.x,y:value.y,z:typeof value.elevation==='number'&&Number.isFinite(value.elevation)?value.elevation:0,size:value.resolution};
  }else selectedCell=null;
 }
 // The mapper reports its own active configuration per frame; the viewer
 // derives every range-band claim from it. Older frames/caches predate the
 // descriptor and explain as "Policy configuration unavailable".
 const policyDescriptor=$derived(parsePolicyDescriptor(frame?.metadata.policy_descriptor));
 const rangeBandLabels=$derived(bandLabels(policyDescriptor));
 // Recorded cache measurements for the current frame (replay). Displayed
 // as RECORDED only; absent fields render N/A, never live values.
 const recorded=$derived(frame?.metadata.recorded_telemetry ?? null);
 // Performance page while replaying: RECORDED cache-build values only.
 const replayRec=$derived(replayTelemetry?.recorded_telemetry??recorded??null);
 const rec=(text:string)=>replayActive()?text+' · RECORDED':text;
 // Live visualization carries no per-cell decision attribution, so the UI
 // never claims a utility promotion — signals render as measured only.
 const cellExplanation=$derived(!inspector?null:explainResolution({
  descriptor:policyDescriptor,
  policyName:typeof status.policy==='string'?status.policy:null,
  rangeM:cellRangeM(inspector.x,inspector.y,frame?.metadata.pose),
  level:typeof inspector.lod_level==='number'?inspector.lod_level:levelFromSize(inspector.resolution),
  sizeM:typeof inspector.resolution==='number'?inspector.resolution:null,
  evidence:{utility:inspector.utility??null,quality:inspector.quality??null,geometryComplexity:inspector.geometry_complexity??null,semanticConfidence:inspector.semantic_confidence??null,semanticClass:inspector.semantic_class??null,semanticLabel:(typeof inspector.semantic_class==='number'&&Number.isFinite(inspector.semantic_class)&&classNames[inspector.semantic_class])||null,motion:inspector.motion??null,drivableEvidence:inspector.drivable_evidence??null,groundEvidence:inspector.ground_evidence??null},
  attribution:{available:false},
 }));
 const cellAnatomyModel=$derived(!inspector?null:cellAnatomy({
  physicalLayers:inspector.physical_layers??null,
  pooled:{mean:inspector.elevation??null,zmin:inspector.height_min??null,zmax:inspector.height_max??null,variance:inspector.height_variance??null,count:inspector.point_count??null},
  resolution:typeof inspector.resolution==='number'?`${Math.round(inspector.resolution*100)} cm`:null,
  lod:typeof inspector.lod_level==='number'?inspector.lod_level:null,
  context:{
   semantic:(typeof inspector.semantic_class==='number'&&Number.isFinite(inspector.semantic_class)&&classNames[inspector.semantic_class])||null,
   semanticConfidence:inspector.semantic_confidence??null,
   motion:motionLabel(inspector.motion),
   traversability:traversabilityLabel(inspector.drivable_evidence),
   quality:inspector.quality??null,
   observations:inspector.point_count??null,
  },
 }));
 const rangeBandNote=$derived(rangeBandLabels?'Range bands from the live mapper configuration.':'Range bands unavailable for this frame.');
 let report=$state<Json|null>(null),reportMeta=$state<(Omit<AcceptedReport,'report'>&{artifactSha256:string|null;cacheLabel:string|null})|null>(null),benchmarkCached=$state(false),previousReport=$state<Json|null>(null),benchmarkState=$state('idle'),benchmarkInput=$state<{frames:number|null;warmup:number|null;repetitions:number|null}>({frames:null,warmup:null,repetitions:null}),benchmarkProgress=$state<Json|null>(null),benchmarkStartedAt=$state<number|null>(null),validationState=$state('idle'),validationResult=$state<Json|null>(null);
 let events=$state<DashboardEvent[]>([]);
 let now=$state(Date.now()),awaitingFrame=$state(false);
 const playbackEnabled=()=>canPlayback(status,busy||replayBusy)&&(playbackMode==='live'||replayActive());
 const labels:Record<string,string>={uniform5:'Uniform 5 cm',uniform40:'Uniform 40 cm',distance_lod:'Distance LOD',utility_lod:'Utility LOD'};
 // Policy chip source: replay cache header while replaying, else live status.
 const policyBadge=$derived(((name)=>name&&labels[name]?labels[name]:name)(replayPolicyName(status))??'—');
 const proc=$derived(processingDisplay(status,telemetry));
 const benchmarkSequence=$derived(benchmarkSequenceFrames(status));
 const plan=$derived(sessionActive(status)?benchmarkPlan(benchmarkInput,benchmarkSequence):null);
 const inputNumber=(value:string)=>{const parsed=Number(value);return value.trim()!==''&&Number.isFinite(parsed)?parsed:null;};
 const benchmarkPhase=$derived(benchmarkLifecycle(benchmarkState));
 const POLICY_SWITCH_NOTE='Changing policy reconfigures the mapper and rebuilds the map from the start of the sequence; accumulated history is not carried over. Use the four-policy benchmark for an equal-input comparison.';
 const liveStale=$derived(telemetryFreshness(telemetry,now)==='Stale');
 const staleAge=$derived(formatTelemetryAge(telemetry,now));
 const teleHz=$derived(telemetryConfiguredHz(config));
 const emptyTelemetry=$derived(status.state==='paused'?'Paused · no samples in this session yet':'Play a configured session to collect telemetry');
 const e2e=()=>telemetry.latency_ms?.end_to_end??{};
 const e2eStat=(key:string,min:number)=>gateStatistic(e2e()[key],e2e().count,min);
 const lastMeasured=()=>lastMeasuredPrefix(liveStale);
 const semWorkload=$derived(semanticDisplay(telemetry.perception?.provider,telemetry.perception?.model,telemetry.perception?.execution_provider,telemetry.perception?.backend,{requested:telemetry.perception?.semantic_requested??telemetry.perception?.requested_mode??telemetry.perception?.requested??telemetry.perception?.requested_provider??telemetry.perception?.semantic_requested_mode??null,actual:telemetry.perception?.semantic_actual??telemetry.perception?.actual??telemetry.perception?.actual_mode??telemetry.perception?.actual_provider??telemetry.perception?.semantic_actual_mode??null,fallbackReason:telemetry.perception?.semantic_fallback_reason??telemetry.perception?.fallback_reason??telemetry.perception?.fallbackReason??null}));
 const format=(value:any,decimals=1)=>typeof value==='number'&&Number.isFinite(value)?value.toLocaleString(undefined,{maximumFractionDigits:decimals}):'—';
 const mb=(value:any)=>typeof value==='number'?format(value/1048576)+' MB':'—';
 function setReport(accepted:AcceptedReport,artifactSha256:string|null=null,cacheLabel:string|null=null){const {report:value,...meta}=accepted;report=value;reportMeta={...meta,artifactSha256,cacheLabel};}
 // The completion event only announces the artifact; the full report is loaded intact.
 async function loadGeneratedReport(event:Json){
  if(typeof event.artifact!=='string'){benchmarkState='failed';error='Benchmark finished without announcing its report artifact.';return;}
  benchmarkState='loading';
  try{setReport(acceptBenchmarkReport(await window.veyra.loadBenchmarkArtifact(event.artifact),'generated'),typeof event.artifact_sha256==='string'?event.artifact_sha256:null,cachedReportLabel(benchmarkCacheInfo(event)));benchmarkState='complete';}
  catch(e){benchmarkState='failed';error=`Benchmark finished but its report could not be loaded: ${e instanceof Error?e.message:String(e)}`;}
 }
 const previousRow=(policy:string)=>qualityResourceRows(previousReport).find(row=>row.policy===policy);
 const tailMs=(value:number|null,reliable:boolean)=>value===null?'—':millis(value)+(reliable?'':' (descriptive)');
 // Hoisted: legend entries and stable viewport callbacks never rebuild per frame.
 const legendItems=classNames.map((name,id)=>({name,id})).filter(item=>item.id!==0);
 const legendCss=new Map<number,string>([...legendItems,{name:'Unknown',id:0}].map(item=>[item.id,cssRGB(semanticRGB(item.id))]));
 function handleStats(value:Json){render={...render,...value,updated_at:Date.now()};}
 // Smooth-replay (demo) presentation state. Replay FPS is a presentation
 // rate (cached snapshots shown per second), never processing throughput.
 let playbackMode=$state<'live'|'replay'>('live');
 let replayFps=$state(30),replayPath=$state(''),replayBusy=$state(false);
 let playbackIntent=$state<'running'|'paused'|null>(null);
 const playbackRunning=()=>playbackIntent==='running'||(playbackIntent===null&&status.state==='running');
 const playbackControl=new PlaybackControl({
  command:name=>window.veyra.command(name),
  onPending:value=>{playbackIntent=value;},
  onStatus:value=>{status=mergeSessionStatus(status,value);},
  onError:value=>{error=value instanceof Error?value.message:String(value);},
 });
 async function togglePlayback(){error='';notice='';await playbackControl.setRunning(!playbackRunning());}
 async function setReplayRate(fps:number){const response=await command('replay_rate',{fps});if(response)replayFps=fps;}
 const replayActive=()=>playbackMode==='replay'&&(status.replay?.active===true);
 const replayToOpen=()=>smoothReplayPath(replayPath,status.auto_replay);
 const playButtonEnabled=()=>canPlayback(status,busy||replayBusy)&&(status.state==='running'||playbackMode==='live'||replayActive()||!!replayToOpen());
 async function openReplay(pathOverride:string|null=null):Promise<boolean>{
  if(replayBusy)return false;replayBusy=true;error='';notice='';
  playbackControl.invalidate();
  try{
   const path=pathOverride??replayToOpen();
   if(!path)throw new Error('Replay is still being prepared. Wait for the cache to be ready.');
   // The replay selector is authoritative; cache contents are rate-independent.
   replayFps=resolveReplayFps(config.playback?.fps,replayFps);
   const r=await window.veyra.command('replay_open',{path,fps:replayFps});
   if(r.status)status=mergeSessionStatus(status,r.status);
   clearSelection();
   playbackMode='replay';seekIndex=0;setChartSource('replay');
   notice=`Smooth replay open: ${r.result?.replay?.frames??status.replay?.frames??'?'} cached frames at ${replayFps} FPS. Processing metrics below are RECORDED, not live.`;
   return true;
  }catch(e){error=e instanceof Error?e.message:String(e);return false;}
  finally{replayBusy=false;}
 }
 // A replay cache is recorded under one policy: switching closes it, the
 // backend prepares or reuses the new policy's cache, and playback resumes.
 // Policy is selectable in Smooth Replay whether or not a cache is open yet
 // (setup view / preparing): the backend reconfigures either way.
 const policyEnabled=()=>canPlayback(status,busy||replayBusy);
 let resumeReplay=$state<{play:boolean,policy:string}|null>(null);
 async function changePolicy(policy:string,select:HTMLSelectElement){const inReplay=playbackMode==='replay';const play=inReplay&&playbackRunning();resumeReplay=null;const response=await command('policy',{policy});if(!response){select.value=status.policy??'distance_lod';return;}if(inReplay){resumeReplay={play,policy};notice=`Preparing smooth replay for ${labels[policy]??policy}…`;}}
 $effect(()=>{if(!resumeReplay||playbackMode!=='replay'||replayBusy)return;const path=policyReplayPath(resumeReplay.policy,status);if(!path)return;const {play}=resumeReplay;resumeReplay=null;void openReplay(path).then(ok=>{if(ok&&play)void togglePlayback();});});
 $effect(()=>{if(playbackMode!=='replay'||status.auto_replay?.state==='failed')resumeReplay=null;});
 // Overview drives the same Smooth Replay as the Viewer: it plays/pauses an
 // open replay, or leaves live mode and opens the prepared cache.
 const cellSelectionNote=(meta:any,wire:unknown,source:unknown)=>cellSelectionLabel(meta?.cell_selection,wire,source,meta?.cell_native_radius_m,format,meta?.cell_recent_scans);
 const overviewReplayUi=()=>replayControl({replayActive:replayActive(),running:playbackRunning(),canOpen:!!replayToOpen(),busy:replayBusy,canPlay:canPlayback(status,busy||replayBusy),autoReplay:status.auto_replay});
 async function overviewPlayPause(){
  if(!replayActive()&&playbackMode==='live'&&playbackRunning())await togglePlayback();
  playbackMode='replay';await playPause();
 }
 async function playPause(){
  if(playbackRunning()){await togglePlayback();return;}
  if(playbackMode==='replay'&&!replayActive()&&!await openReplay())return;
  await togglePlayback();
 }
 async function closeReplay(){
  if(replayBusy)return;replayBusy=true;error='';notice='';
  playbackControl.invalidate();
  try{
   const r=await window.veyra.command('replay_close');
   if(r.status)status=mergeSessionStatus(status,r.status);
   clearSelection();
   playbackMode='live';setChartSource('live');notice='Live processing mode. Playback speed is constrained by actual compute.';
  }catch(e){error=e instanceof Error?e.message:String(e);}
  finally{replayBusy=false;}
 }
 async function demoPlayback(){
  // Presentation preset only: never changes mapping/perception values.
  replayFps=30;view='driver';follow=true;accumulate=5;setViewMode('both');showRings=true;
  workspace='Map';notice='Demo preset: smooth replay · 30 FPS · driver camera · 5-scan accumulation. Open a replay cache to play.';
  if(!replayPath)notice+=' Enter the *.veyra-replay path first.';
 }
 async function action(fn:()=>Promise<any>){if(busy)return;busy=true;error='';notice='';try{return await fn();}catch(e){error=e instanceof Error?e.message:String(e);awaitingFrame=false;}finally{busy=false;}}
 function clearSessionView(){playbackControl.invalidate();frame=null;telemetry={};replayTelemetry=null;render={};telemetryHistory.reset();samples=[];chartSource=null;replayOrigin=null;inspector=null;selectedCell=null;}
 async function command(name:string,args:Json={}){return action(async()=>{const reload=['sequence','reset','policy'].includes(name);if(reload){clearSessionView();awaitingFrame=true;}if(name==='seek')clearSelection();const r=await window.veyra.command(name,args);if(r.status)status=mergeSessionStatus(status,r.status);if(reload){const preview=await window.veyra.command('step');if(preview.status)status=preview.status;}return r;});}
let governorOverride=$state('automatic');
function syncGovernorOverride(value:unknown){if(value==='automatic'||value==='disabled'||value==='conserve')governorOverride=value;}
 async function setGovernor(mode:string){const previous=governorOverride;governorOverride=mode;const response=await command('governor',{mode});if(!response)governorOverride=previous;}
 async function setLayer(layer:string){const response=await command('layer',{layer});if(response){mode=layer;notice=`Layer changed to ${layer}.`;
  // Points have no LOD/utility colour and would bury the cells; reveal the map.
  if(layer==='lod'||layer==='utility')setViewMode('map');}}
 async function stopRuntime(){await action(async()=>{const response=await window.veyra.stop();if(response?.status)status=response.status;clearSessionView();awaitingFrame=false;notice='Runtime stopped. Open the dataset again to begin a new session.';});}
 async function runValidation(){await action(async()=>{validationState='running';validationResult=null;try{const response=await window.veyra.command('validation');if(response?.status)status=response.status;if(response?.result)validationResult=response.result;validationState=response?.result?.status==='pass'?'pass':'fail';}catch(error){validationState='fail';throw error;}});}
 // A matching durable cache entry is served (labelled CACHED) instead of remeasuring; force always remeasures.
 async function runBenchmark(force=false){if(!plan)return;const request=plan;await action(async()=>{benchmarkState='running';benchmarkCached=false;benchmarkProgress={plan:{count:request.count,warmup_frames:request.warmup,repetitions:request.repetitions,policies:4}};benchmarkStartedAt=Date.now();try{const response=await window.veyra.command('benchmark',{dataset:status.dataset,sequence:status.sequence,count:request.count,warmup_frames:request.warmup,repetitions:request.repetitions,...(force?{force:true}:{})});benchmarkCached=Boolean(response?.cached??response?.result?.cached);if(response?.result?.plan&&!benchmarkProgress?.progress)benchmarkProgress={plan:response.result.plan};}catch(e){benchmarkState='failed';benchmarkProgress=null;throw e;}});}
 async function cancelBenchmark(){try{await window.veyra.command('benchmark_cancel');notice='Cancelling the benchmark…';}catch(e){error=e instanceof Error?e.message:String(e);}}
 async function restartRuntime(){await action(async()=>{clearSessionView();awaitingFrame=true;const response=await window.veyra.restart();if(response.status)status=response.status;if(status.frames){const preview=await window.veyra.command('step');if(preview.status)status=preview.status;}else{awaitingFrame=false;notice='Runtime restarted. Open a dataset preview to continue.';}});}
function confirmSaved(ok:unknown,saved:string,cancelled:string){notice=ok?saved:cancelled;}
 function refreshText(){configText=JSON.stringify(config,null,2);}
 async function chooseDataset(){await action(async()=>{const response=await window.veyra.chooseDataset(dataset);if(response)applyCatalog(response);});}
 function applyCatalog(response:Json){catalog=response.result??response;const first=catalog!.sequences?.find((s:Json)=>s.frames>0);sequence=first?.id??'';if(catalog!.dataset)dataset=catalog!.dataset;config={...config,dataset,dataset_root:catalog!.root,sequence};refreshText();notice=first?'Dataset inspected. Select a sequence, then open its preview.':'No supported frames found. Check the dataset format and selected directory.';}
 async function configure(){
  await action(async()=>{
   const next=JSON.parse(configText||JSON.stringify(config));
   await window.veyra.validateConfig(next);
   const response=await window.veyra.configure(next);
   config=next;syncGovernorOverride(next.map?.governor_override);
   replayFps=resolveReplayFps(next.playback?.fps,replayFps);
   if(response.status)status=response.status;
   clearSessionView();awaitingFrame=true;workspace='Map';
   notice='Processing the first frame…';
   const first=await window.veyra.command('step');
   if(first.status)status=mergeSessionStatus(status,first.status);
   playbackMode=next.playback?.full_sequence?'replay':'live';
   replayPath='';
   notice=frame?'Preview received. Use Play to continue.':'Frame processed. Waiting for visualization…';
  });
 }
 function updateConfig(next:Json){config=next;if([15,30,60].includes(next.playback?.fps))replayFps=next.playback.fps;refreshText();}
 async function selectDataset(value:string){const root=catalog?.root;dataset=value;catalog=null;sequence='';updateConfig({...config,dataset,dataset_root:'',sequence:''});
  // Keep the chosen directory: only the format changed.
  if(root&&window.veyra.inspectDataset)await action(async()=>applyCatalog(await window.veyra.inspectDataset!(value,root)));}
 function selectSequence(value:string){sequence=value;updateConfig({...config,sequence});}
 async function importConfig(){await action(async()=>{
  const loaded=await window.veyra.openConfig();if(!loaded)return;
  config=loaded;dataset=loaded.dataset??dataset;sequence=loaded.sequence??'';
  if([15,30,60].includes(loaded.playback?.fps))replayFps=loaded.playback.fps;
  catalog=null;preset=loaded.preset??'LowResource';
  syncGovernorOverride(loaded.map?.governor_override);refreshText();
  notice='Preset loaded. Choose its dataset directory to confirm the available sequence.';
 });}
 async function openDirect(){await configure();}
 function applyPreset(){config=profileConfig(config,preset);governorOverride='automatic';refreshText();}
 onMount(()=>{
  refreshText();if(!window.veyra){error=nativeRuntimeUnavailableMessage;return;}
  void action(async()=>{info=await window.veyra.info();if(info.status)status=info.status;});
  const off=window.veyra.onEvent(event=>{
   events=recordEvent(events,event);
   const diagnostic=diagnosticMessage(event);if(diagnostic){error=diagnostic;awaitingFrame=false;}
   if(event.type==='status'){status={...status,...event};if(event.error)error=event.error.process+': '+event.error.message;}
   // Sparse replay telemetry must never clobber live measurements: the
  // Judge strip and metric strip read recorded values explicitly while
  // replaying, and live telemetry simply goes stale underneath.
  if(event.type==='telemetry'){setChartSource(event.replay===true?'replay':'live');if(event.replay===true){replayTelemetry=event;if(replayOrigin===null&&typeof event.timestamp==='number'&&Number.isFinite(event.timestamp))replayOrigin=event.timestamp;const sample=replayChartSample(event,replayOrigin??NaN);if(sample){telemetryHistory.append(sample,status.state==='running'?'running':status.state);samples=[...telemetryHistory.values()];}}else{replayTelemetry=null;telemetry=event;const sample=telemetryChartSample(event);if(sample){const state=status.state==='running'&&event.state==='running'?'running':status.state;telemetryHistory.append(sample,state);samples=[...telemetryHistory.values()];}}}
   if(event.type==='desktop_telemetry')desktop=event;
   if(event.type==='benchmark'){const phase=benchmarkLifecycle(event.state);if(event.error){benchmarkState='failed';benchmarkProgress=null;error=`Benchmark failed: ${String(event.error.message??event.error)}`;}else if(phase==='complete'){benchmarkProgress=null;void loadGeneratedReport(event);}else if(phase==='running'){benchmarkState='running';benchmarkProgress=event;if(typeof event.started_at==='number')benchmarkStartedAt=event.started_at*1000;}else if(phase==='cancelled'){benchmarkState='cancelled';benchmarkProgress=null;notice='Benchmark cancelled; no report was produced.';}else benchmarkState=phase;}
   if(event.type==='validation'){validationState=validationOutcome(event);if(event.result)validationResult=event.result;}
  });
  const offVisual=window.veyra.onVisualization(value=>{try{if(!acceptFrame(value,frame,status.state,awaitingFrame))return;frame=value;awaitingFrame=false;notice='';refreshSelection();}catch(e){error=`Visualization failed: ${e instanceof Error?e.message:String(e)}`;awaitingFrame=false;}});
  const clock=setInterval(()=>{now=Date.now();},1000);
  const subscriptionError=(event:Event)=>{error=`Desktop event connection failed: ${(event as CustomEvent).detail}`;};
  window.addEventListener('veyra-subscription-error',subscriptionError);
  return()=>{off();offVisual();clearInterval(clock);window.removeEventListener('veyra-subscription-error',subscriptionError);};
 });
</script>

<div class="application">
 <aside class="rail">
  <div class="brand"><img class="brand-logo" src={veyraLogo} alt="Veyra logo"/><span>VEYRA<small>Map smarter.<br/>Move safer.</small></span></div>
  <nav aria-label="Workspaces">{#each [['Dashboard','Overview','home'],['Map','Viewer','map'],['Datasets','Session setup','database'],['Performance','Performance','chart'],['Benchmarks','Evaluation','check']] as [key,name,icon]}<button class:active={workspace===key} aria-current={workspace===key?'page':undefined} onclick={()=>workspace=key}><Icon name={icon}/>{name}</button>{/each}</nav>
  <div class="rail-bottom"><div class="rail-session"><span class="runtime-dot" class:online={sessionActive(status)}></span><div><strong>{runtimeLabel(status.state)}</strong><small>{status.dataset?status.dataset+' · '+(status.sequence??''):'Choose a source to begin'}</small></div></div><span class="muted">Veyra {info.version??'0.1.0'}</span></div>
 </aside>
 <main>
  <header>
   <div class="header-title"><div><h1>{workspace==='Dashboard'?'Overview':workspace==='Map'?'Viewer':workspace==='Performance'?'Performance':workspace==='Benchmarks'?'Evaluation':'Session setup'}</h1><span class="status-pill" class:running={status.state==='running'} class:failed={status.state==='error'}><i></i>{runtimeLabel(status.state)}</span>{#if liveStale}<span class="stale-badge" title="Values are last measured, not live.">Last measured · {staleAge??'stale'}</span>{/if}</div><p>{workspace==='Datasets'?'Configure a source and open its first frame.':workspace==='Benchmarks'?'Compare map quality against measured resource cost.':workspace==='Performance'?'Measured pipeline, process and map resources.':'Adaptive semantic 2.5D mapping'}</p></div>
   <div class="header-right"><div class="session-label"><Icon name="database" size={17}/><span id="header-scenario">{sessionLabel(status,replayActive())}</span></div><button class="export-button" disabled={busy} title="Export runtime configuration, recent errors and diagnostics" onclick={()=>action(async()=>{const saved=await window.veyra.diagnostics();confirmSaved(saved,'Diagnostics exported.','Diagnostics export cancelled — no file written.');})}><Icon name="export" size={17}/>Diagnostics</button></div>
  </header>
  {#if error}{@const recovery=errorRecovery(error)}<div class="alert" role="alert"><div class="alert-content"><strong>{recovery.title}</strong><p>{recovery.action}</p><details><summary>Technical detail</summary><pre>{error}</pre></details></div>{#if recovery.restart}<button disabled={busy} onclick={restartRuntime}>Restart runtime</button>{:else}<button disabled={busy} onclick={()=>workspace='Datasets'}>Review setup</button>{/if}<button aria-label="Dismiss error" onclick={()=>error=''}><Icon name="close" size={18}/></button></div>{/if}
  {#if notice}<div class="notice" role="status">{notice}</div>{/if}
  {#if workspace==='Dashboard'}
   <Dashboard {status} {telemetry} {frame} {report} {events} {busy} {awaitingFrame} replay={replayActive()} replayUi={overviewReplayUi()} onReplayPlayPause={overviewPlayPause} openDataset={()=>workspace='Datasets'} openPerformance={()=>workspace='Performance'} openMap={()=>workspace='Map'} openBenchmarks={()=>workspace='Benchmarks'}/>
  {:else if workspace==='Map'}
   <div class="map-workspace">
    <aside class="layer-panel"><div class="panel-heading">VIEW <span>RAW / MAP</span></div>
     <div class="segmented" role="group" aria-label="Raw and map visibility">{#each [['raw','Raw'],['both','Both'],['map','Map']] as [value,label]}<button class:active={viewMode===value} onclick={()=>setViewMode(value)}>{label}</button>{/each}</div>
     <p class="hint">Raw LiDAR points vs adaptive 2.5D map cells — never the same thing.</p><label class="accumulate" title="Display only: overlays recent pose-aligned scans. The mapper still receives one scan per frame.">Accumulate<select bind:value={accumulate} disabled={viewMode==='map'}>{#each [[1,'off'],[5,'5 scans'],[10,'10 scans'],[20,'20 scans'],[50,'50 scans']] as [value,label]}<option value={value}>{label}</option>{/each}</select></label><div class="separator"></div>
     <div class="panel-heading">LAYERS <span>DISPLAY</span></div>
     {#each [['semantic','Semantic'],['elevation','Elevation'],['ground','Ground'],['terrain','Traversability'],['motion','Motion'],['lod','LOD resolution'],['utility','Utility']].filter(([value])=>MOTION_FEATURE_ENABLED||value!=='motion') as [value,label]}
      <button class="layer" class:selected={mode===value} onclick={()=>setLayer(value)} disabled={!playbackEnabled()} title={value==='lod'?'Cell size by level: L0 5 cm, L1 10 cm, L2 20 cm, L3 40 cm':value==='utility'?'Per-cell promotion signal 0–1 (quality-gated)':label}><span class="layer-dot" style:background={value==='lod'?'#45d3c9':undefined}></span>{label}{#if layerUnavailable(frame,value)}<small>n/a</small>{/if}</button>
     {/each}
     <div class="separator"></div><label class="toggle"><input type="checkbox" bind:checked={boundaries}/>Cell boundaries</label><label class="toggle"><input type="checkbox" bind:checked={follow}/>Follow robot</label><label class="toggle" title="DistanceLOD bands: 0–10 m → 5 cm, 10–30 m → 10 cm, 30–60 m → 20 cm, 60–100 m → 40 cm"><input type="checkbox" bind:checked={showRings}/>Range rings</label><p class="hint policy-hint">{POLICY_SWITCH_NOTE}</p>
     <div class="panel-heading space-top" title={GLOSSARY['LOD']}>RESOLUTION <span title={GLOSSARY['LOD']}><Icon name="info" size={14}/></span></div>{#each ['5 cm','10 cm','20 cm','40 cm'] as level,i}<div class="legend-row"><i style:background={['#33d9f2','#4dd980','#ffb340','#d966d9'][i]}></i><span>L{i} · {level}{#if rangeBandLabels}<small> · {rangeBandLabels[i]}</small>{/if}</span><b>{format(telemetry.map?.cells_by_level?.[i],0)}</b></div>{/each}
     <div class="legend-row"><span>Splits / s</span><b>{format(telemetry.map?.splits_per_second,2)}</b></div><div class="legend-row"><span>Merges / s</span><b>{format(telemetry.map?.merges_per_second,2)}</b></div>{#if !rangeBandLabels}<p class="hint">{rangeBandNote}</p>{/if}
     {#if inspector}<div class="inspector"><div class="panel-heading">CELL INSPECTOR <span>MEASURED</span></div>{#each inspectorRows(inspector) as row}<div title={row.hint}><span>{row.label}</span><b>{row.value}</b></div>{/each}
      {#if cellExplanation}<div class="explanation"><div class="panel-heading">WHY THIS RESOLUTION? <span>DERIVED</span></div><strong>{cellExplanation.headline}</strong><p>{cellExplanation.detail}</p>{#if cellExplanation.signals.length}<details><summary>Measured signals ({cellExplanation.signals.length})</summary>{#each cellExplanation.signals as signal}<div><span>{signal}</span></div>{/each}</details>{/if}{#if cellExplanation.unavailable.length}<p class="hint">Unavailable: {cellExplanation.unavailable.join(', ')} — shown as missing, never guessed.</p>{/if}</div>{/if}
      {#if cellAnatomyModel}<CellAnatomy anatomy={cellAnatomyModel}/>{/if}
      <button onclick={clearSelection}>Close</button></div>{:else}<p class="hint">Click a map cell to inspect its stored XY + height/statistics.</p>{/if}
    </aside>
    <section class="map-stage" aria-label="LiDAR and adaptive map">
     <MapCanvas {frame} {mode} {showPoints} {showCells} {boundaries} {view} {follow} {accumulate} {showRings} {selectedCell} onStats={handleStats} onInspect={handleInspect}/>
     <div class="map-overlay-top">
      <div class="map-toolbar"><div class="segmented">{#each ['orbit','top','driver'] as camera}<button class:active={view===camera} onclick={()=>view=camera}>{camera}</button>{/each}</div><button class="map-chip" class:active={judge.active} title="Show semantic colors and range rings while keeping the current camera" onclick={toggleJudgeView}>Judge View</button><button class="map-chip" title="Save a screenshot of the map" disabled={!frame||busy} onclick={()=>action(async()=>{const saved=await window.veyra.screenshot();confirmSaved(saved,'Screenshot saved.','Screenshot cancelled — no file written.');})}><Icon name="camera" size={14}/>Screenshot</button>{#if showCells}<details class="representation-banner" title={GLOSSARY['2.5D']}><summary aria-label="Representation · Adaptive 2.5D Grid — what is 2.5D?">2.5D <span aria-hidden="true">ⓘ</span></summary><div class="representation-pop"><strong>Representation · Adaptive 2.5D Grid</strong><span>Rendered in 3D · Stored as XY cells + height/statistics</span><b>What is 2.5D?</b><p>Veyra stores one adaptive XY cell containing height and scene statistics rather than maintaining a dense XYZ voxel volume. (X,Y) → elevation + statistics.</p></div></details>{/if}<span class="policy-badge" title={replayActive()?'Policy recorded in the replay cache — not the live mapper':'Active mapping policy driving the mapper — not just a dropdown state'}>Policy · {policyBadge}</span></div>
      {#if judge.active}<div class="judge-strip" role="status" aria-label="Judge view metrics">{#if replayActive()}<span class="judge-tag" title="Replay: values were RECORDED during the cache build — not live measurements. N/A = not stored in the replay cache (N/A DURING REPLAY).">RECORDED</span>{/if}{#each (replayActive()?[
        {label:'Cells',...compactRecorded(recorded?.active_cells,(v)=>format(v,0))},
        {label:'Splits/s',text:'N/A',title:'N/A DURING REPLAY — split rate is not stored in the replay cache'},
        {label:'Merges/s',text:'N/A',title:'N/A DURING REPLAY — merge rate is not stored in the replay cache'},
        {label:'Map update',...compactRecorded(recorded?.map_update_ms,(v)=>format(v,2)+' ms')},
        {label:'Map memory',...compactRecorded(recorded?.logical_bytes,mb)},
       ]:[
        {label:'Cells',text:format(telemetry.map?.active_cells,0),title:'Live active leaf cells'},
        {label:'Splits/s',text:format(telemetry.map?.splits_per_second,2),title:'Live cell splits per second'},
        {label:'Merges/s',text:format(telemetry.map?.merges_per_second,2),title:'Live cell merges per second'},
        {label:'Map update',text:format(telemetry.latency_ms?.mapping,2)+' ms',title:'Live mapper update latency'},
        {label:'Map memory',text:mb(telemetry.map?.logical_bytes),title:'Live C++ logical map bytes'},
       ]) as chip}<span class="judge-metric" title={chip.title}><small>{chip.label}</small><b>{chip.text}</b></span>{/each}</div>{/if}
     </div>
     {#if !frame}<div class="map-empty" role="status"><h2>{error?'Preview unavailable':awaitingFrame?'Processing your first frame…':'Open a dataset to begin'}</h2><p>{error?'The error above explains what failed. Return to Dataset to check the session.':awaitingFrame?'The runtime is preparing LiDAR points and map cells. The preview appears when those bytes reach this viewer.':'Choose a dataset directory and sequence, then open its preview.'}</p>{#if !awaitingFrame}<button class="primary" onclick={()=>workspace='Datasets'}><Icon name="folder" size={18}/>Set up a session</button>{/if}</div>{/if}
     <div class="map-overlay-bottom">
      {#if frame&&mode==='motion'&&layerUnavailable(frame,'motion')}<div class="layer-warning">Motion evidence unavailable for this dataset — no dataset timestamps, so nothing is tracked or drawn as moving. Static map evidence is unaffected.</div>
      {:else if frame&&layerUnavailable(frame,mode)}<div class="layer-warning">{mode[0].toUpperCase()+mode.slice(1)} values are unavailable in the current map snapshot.</div>{/if}
      {#if frame&&(mode==='semantic')}<details class="map-legend" aria-label="Semantic legend" open={judge.active}><summary><span class="legend-title">Classes · {frame?.metadata.pipeline_status?.semantic==='ground_truth'?'dataset ground truth':'model inference'}{#if frame?.metadata.pipeline_status?.semantic==='ground_truth'} · DEBUG/EVAL{/if}</span><small>{legendItems.length+1}</small></summary><div class="legend-grid">{#each legendItems as item}<span><i style:background={legendCss.get(item.id)}></i>{item.name}</span>{/each}<span><i style:background={legendCss.get(0)}></i>Unknown</span></div></details>{/if}
      {#if frame&&mode==='terrain'}<details class="map-legend" aria-label="Traversability legend" open><summary><span class="legend-title">Traversability</span></summary><div class="legend-grid"><span><i style:background="#33d980"></i>Drivable</span><span><i style:background="#f24d59"></i>Non-drivable</span><span><i style:background="#59616b"></i>Unknown — never drivable</span></div></details>{/if}
      {#if frame&&mode==='motion'}<details class="map-legend" aria-label="Motion legend" open><summary><span class="legend-title">Motion state</span></summary><div class="legend-grid"><span><i style:background="#336699"></i>No motion seen</span><span><i style:background="#b35533"></i>Moving</span><span><i style:background="#59616b"></i>Unavailable</span></div></details>{/if}
      <div class="map-footer"><div class="map-coordinate"><span>WORLD · ODOM</span><span>Frame {frame?.metadata.frame_id??status.index??'—'} · {frame?.metadata.dataset??status.dataset??'—'}/{frame?.metadata.sequence??status.sequence??'—'} · {format(frame?.metadata.n_points,0)} pts · {frame?.metadata.range_m?`≤ ${frame.metadata.range_m} m`:'full range'}</span><span>{format(render.source_points??frame?.metadata.points?.count,0)} source points · {format(render.rendered_points??frame?.metadata.points?.count,0)} rendered{#if (render.accumulated_scans??1)>1} from {render.accumulated_scans} scans{/if} · {format(render.rendered_cells??frame?.metadata.cells?.count,0)} cells drawn ({cellSelectionNote(frame?.metadata,render.wire_cells??frame?.metadata.cells?.count,render.source_cells??frame?.metadata.cells?.count)}){#if (render.wire_cells??0)>(render.rendered_cells??0)} · viewport clamped{/if} · {render.sampling_active?'SAMPLING ACTIVE':'FULL VIEW'}</span></div>
      <details class="event-drawer"><summary>Events / Diagnostics ({events.length})</summary><div class="event-list">{#each events.slice(-30).reverse() as event}<div class="event-item"><i class:error={event.kind==='error'}></i><time>{new Date(event.time).toLocaleTimeString(undefined,{hour12:false})}</time><p>{event.message}</p></div>{:else}<div class="events-empty">No runtime events yet.<span>Session changes and backend diagnostics appear here.</span></div>{/each}</div></details></div>
     </div>
    </section>
   </div>
   <div class="playback"><div class="segmented" role="group" aria-label="Playback mode"><button class:active={playbackMode==='live'} onclick={()=>{if(playbackMode!=='live')void closeReplay();}} title="Live processing: dataset → perception → mapper. Speed is constrained by actual compute.">Live</button><button class:active={playbackMode==='replay'} onclick={()=>{playbackMode='replay';workspace='Map';}} title="Smooth replay: precomputed cached snapshots, no perception/mapping per frame.">Smooth Replay</button></div>{#if replayActive()}<span class="replay-badge" title="Cached snapshots presented at the replay rate. This is NOT processing throughput.">REPLAY · CACHED · {status.replay?.fps??replayFps} FPS</span>{/if}<div class="playback-buttons"><button title={replayActive()?'Restart replay from frame 0':'Reset map'} disabled={!playbackEnabled()} aria-label="Reset map" onclick={()=>replayActive()?command('seek',{index:0}):command('reset')}><Icon name="restart" size={18}/></button><button class="play-button" disabled={!playButtonEnabled()} aria-label={playbackRunning()?'Pause replay':'Play replay'} onclick={playPause}><Icon name={playbackRunning()?'pause':'play'} size={18}/></button><button title="Step frame" disabled={!playbackEnabled()} aria-label="Next frame" onclick={()=>command('step')}><Icon name="next" size={18}/></button></div><div class="timeline"><div><span>FRAME {format(status.index,0)}</span><span>{format(status.frames,0)} frames</span></div><input aria-label="Seek frame" type="range" min="0" max={Math.max(0,(status.frames??1)-1)} value={status.index??0} oninput={event=>seekIndex=Number(event.currentTarget.value)} onchange={()=>command('seek',{index:seekIndex})} disabled={!playbackEnabled()}/></div><select disabled={!playbackEnabled()||(playbackMode==='replay'&&!replayActive())} aria-label="Playback speed" value={status.speed??1} onchange={event=>command('speed',{speed:Number(event.currentTarget.value)})}>{#each (replayActive()?[.5,1,2]:[.25,.5,1,2,4,8]) as speed}<option value={speed}>{speed}×</option>{/each}</select><select disabled={!policyEnabled()} aria-label="Mapping policy" title={playbackMode==='replay'?'Switching policy prepares (or reuses) a smooth replay cache recorded with that policy, then resumes.':POLICY_SWITCH_NOTE} value={status.policy??'distance_lod'} onchange={event=>changePolicy(event.currentTarget.value,event.currentTarget)}>{#each policies as policy}<option value={policy}>{labels[policy]}</option>{/each}</select></div>
   {#if playbackMode==='replay'&&!replayActive()}<div class="replay-setup" role="group" aria-label="Smooth replay setup">{#if status.auto_replay?.state==='preparing'}<span>Preparing smooth replay: {format(status.auto_replay.done,0)} / {format(status.auto_replay.frames,0)} frames</span>{:else if status.auto_replay?.state==='pending'}<span>Preparing smooth replay after preview…</span>{:else if status.auto_replay?.state==='ready'}<span>{format(status.auto_replay.frames,0)} frames ready. Press Play.</span>{:else if status.auto_replay?.state==='failed'}<span>Replay preparation failed: {status.auto_replay.error}</span>{/if}<input aria-label="Replay cache path" placeholder="Optional manual *.veyra-replay path" bind:value={replayPath}/><select aria-label="Replay rate" bind:value={replayFps}>{#each [15,30,60] as fps}<option value={fps}>{fps} FPS</option>{/each}</select><button class="primary" disabled={replayBusy||!replayToOpen()} onclick={()=>openReplay()}>{replayBusy?'Opening…':'Open replay'}</button><button disabled={replayBusy} onclick={demoPlayback} title="Presentation preset only: 30 FPS, driver camera, 5-scan accumulation. Never changes mapping/perception.">Demo preset</button></div>{/if}
   {#if replayActive()}<div class="replay-strip" role="status"><span>Replay {status.replay?.position??status.index}/{format(status.replay?.frames??status.frames,0)} · {status.replay?.dataset??''} {status.replay?.sequence??''} · policy {status.replay?.policy??''}</span><span>Prefetch {status.replay?.prefetch_frames??0} frames · underruns {status.replay?.underruns??0}</span><label>Replay rate <select aria-label="Replay rate" disabled={busy||replayBusy} value={status.replay?.fps??replayFps} onchange={event=>setReplayRate(Number(event.currentTarget.value))}>{#each [15,30,60] as fps}<option value={fps}>{fps} FPS</option>{/each}</select></label><button onclick={demoPlayback}>Demo preset</button><button onclick={closeReplay}>Back to Live</button></div>{/if}
   <div class="metric-strip">
    <div title={replayActive()?'Recorded processing rate from cache build — NOT live throughput. Live processing is N/A during replay.':'Completed backend frame throughput'}><span>Processing{#if replayActive()} · RECORDED{/if}</span><b>{replayActive()?'N/A DURING REPLAY':proc.label}</b><small>{replayActive()?'recorded during cache build':proc.sub}</small></div>
    <div title={replayActive()?'Cached snapshots presented per second (presentation rate, not compute).':'Latest measured C++ map-update latency'}><span>{replayActive()?'Replay FPS':'Map update'}</span><b>{replayActive()?format(status.replay?.fps??replayFps,0):format(telemetry.latency_ms?.mapping,2)+(telemetry.latency_ms?.mapping!=null?' ms':'')}</b></div>
    <div title={replayActive()?'Recorded logical bytes from cache build — NOT live memory.':'Live C++ logical map bytes'}><span>Map memory{#if replayActive()} · RECORDED{/if}</span><b>{replayActive()?formatRecorded(recorded?.logical_bytes,mb):mb(telemetry.map?.logical_bytes)}</b></div>
    <div title={replayActive()?'Process RSS is not measured during replay.':'OS-measured C++ mapper process RSS'}><span>Mapper RSS</span><b>{replayActive()?'N/A DURING REPLAY':mb(telemetry.processes?.find((p:Json)=>p.name==='mapper')?.rss_bytes)}</b></div>
    <div><span>Active cells{#if replayActive()} · RECORDED{/if}</span><b>{replayActive()?formatRecorded(recorded?.active_cells,(v)=>format(v,0)):format(telemetry.map?.active_cells,0)}</b></div>
    <div title="Three.js viewport throughput"><span>Render FPS{#if isRenderStale(render)} · stale{/if}</span><b>{format(render.fps)}</b></div>
    <div title={replayActive()?'Backend drops are not measured during replay.':'Processing drops; visualization supersession is reported separately'}><span>Dropped frames</span><b>{replayActive()?'N/A DURING REPLAY':format(telemetry.dropped_frames,0)}</b></div>
   </div>
  {:else if workspace==='Performance'}
   <div class="workspace-scroll performance-page"><div class="page-intro"><div><h2>Every stage, accounted for.</h2>{#if replayActive()}<p>Smooth Replay · RECORDED during cache build · trailing 60 seconds · elapsed time, not calendar time.</p><p title="Cached snapshots presented per second — presentation rate, not processing throughput.">Replay rate {format(status.replay?.fps??replayFps,0)} FPS{replayTelemetry?.replay_effective_fps!=null?` · effective ${format(replayTelemetry.replay_effective_fps,1)} FPS`:''} — presentation rate, not processing throughput.</p>{:else}<p>Live runtime telemetry · trailing 60 seconds · elapsed time, not calendar time.</p>{/if}</div><span class="chip">{replayActive()?'SMOOTH REPLAY · RECORDED during cache build':String(status.state??'IDLE').toUpperCase()} · {samples.length} samples</span></div>
   {#if !replayActive()}<TelemetrySummary {telemetry} renderer={render} {now} />{/if}
    <div class="stats-grid"><div class="stat-card" title="Actual completed backend frame throughput; state-aware, never measured zero."><span>{rec('PROCESSING')}</span><strong>{replayActive()?formatRecorded(replayRec?.map_metrics?.fps,(v)=>format(v,1)+' FPS'):proc.label}</strong><small>{replayActive()?'recorded during cache build — not live throughput':proc.sub}</small></div>{#each [['ROLLING E2E p50','p50',MIN_SAMPLES.p50],['ROLLING E2E p95','p95',MIN_SAMPLES.p95],['ROLLING E2E p99','p99',MIN_SAMPLES.p99]] as [label,key,minimum]}{@const stat=e2eStat(String(key),Number(minimum))}<div class="stat-card" title="Rolling backend end-to-end latency over the last 600 completed frames — same canonical source as Live Mapping CURRENT E2E p95."><span>{label}</span>{#if replayActive()}<strong>N/A DURING REPLAY</strong><small>end-to-end latency is not recorded in the cache</small>{:else}<strong>{stat.text} <small>ms</small></strong><small>{lastMeasured()}{stat.sub}</small>{/if}</div>{/each}</div>
    <section class="card workload" aria-label="Measurement workload"><h3>Workload <span>{liveStale?'LAST MEASURED':'LIVE'}</span></h3><div class="data-row"><span>Dataset · sequence</span><b>{status.dataset??'—'}{status.sequence?' · '+status.sequence:''}</b></div><div class="data-row"><span>Policy · frames</span><b>{labels[status.policy]??status.policy??'—'} · {format(status.index,0)} / {format(status.frames,0)}</b></div><div class="data-row"><span>Semantic source</span><b title={semWorkload.sourceSub}>{telemetry.perception==null?'—':semWorkload.source}{#if telemetry.perception!=null&&semWorkload.debugChip} · {semWorkload.debugChip}{/if}</b></div>{#if semWorkload.isFallback}<p class="hint">{semWorkload.bannerSub}</p>{/if}<div class="data-row"><span>Execution</span><b title={semWorkload.executionSub}>{telemetry.perception==null?'—':semWorkload.execution}</b></div><div class="data-row"><span>Build · config</span><b>{status.build_mode??'—'} · {status.config_digest?.slice(0,12)??'NO SESSION'}</b></div><p class="hint">Identical workload fields must accompany every cross-hardware screenshot. Points/frame and commit travel with benchmark artifacts.</p></section>
    <div class="chart-grid"><section class="card"><h3>Throughput <span>{rec('FPS')}</span></h3><Chart {samples} metric="fps" label={rec('Processing FPS')} emptyMessage={emptyTelemetry}/></section><section class="card"><h3>End-to-end latency <span>p95 · ms</span></h3><Chart {samples} metric="e2eP95Ms" label="End-to-end p95" color="#c29cff" emptyMessage={emptyTelemetry} unavailableMessage={replayActive()?'N/A DURING REPLAY — not recorded in the cache':'p95 appears after 20 completed frames'}/></section><section class="card"><h3>{replayActive()?'Mapper RSS':'Backend process memory'} <span>{rec('RSS · MB')}</span></h3><Chart {samples} metric="backendRssMb" label={replayActive()?'Mapper RSS · RECORDED':'Runtime + mapper RSS'} color="#ffba6b" emptyMessage={emptyTelemetry}/></section><section class="card"><h3>Mapper latency <span>{rec('p95 · ms')}</span></h3><Chart {samples} metric="mapperP95Ms" label={rec('Mapper p95')} color="#78b9ff" emptyMessage={emptyTelemetry} unavailableMessage="p95 appears after 20 measured map updates"/></section><section class="card"><h3>Perception latency <span>{rec('ms')}</span></h3><Chart {samples} metric="perceptionMs" label={rec('Perception')} emptyMessage={emptyTelemetry}/></section><section class="card"><h3>Active map cells <span>{rec('cells')}</span></h3><Chart {samples} metric="activeCells" label={rec('Active cells')} color="#188252" emptyMessage={emptyTelemetry}/></section></div>
    <div class="two-columns"><section class="card"><h3>Processes <span>CPU / memory</span></h3><table><thead><tr><th>Process</th><th>PID</th><th>CPU</th><th>RSS</th></tr></thead><tbody>{#each [...(telemetry.processes??[]),...(desktop.processes??[])] as process}<tr><td>{process.name}</td><td>{process.pid??'—'}</td><td>{format(process.cpu_percent)}%</td><td>{mb(process.rss_bytes)}</td></tr>{/each}</tbody></table><p class="hint">CPU may exceed 100% across cores. Unavailable measurements display —. {FIRST_CPU_SAMPLE_NOTE} Python rows are measured per frame by the Python reporter; desktop process rows are emitted only when the native shell can measure them. {MEMORY_DOMAIN_NOTE}</p></section><section class="card"><h3>Frame stages <span>{replayActive()?'ms · RECORDED + live serve':'ms'}</span></h3>{#if replayActive()}{#each [...Object.entries(replayRec?.perception_timings_ms??{}).filter(([k])=>MOTION_FEATURE_ENABLED||k!=='temporal').map(([k,v])=>[`${k==='total'?'Perception total':k} · RECORDED`,v]),['Map update p50 · RECORDED',replayRec?.map_update_ms],['Replay serve · LIVE',replayTelemetry?.replay_serve_ms]] as [label,value]}<div class="data-row"><span>{label}</span><b>{format(value,2)}</b></div>{/each}<p class="hint">Stage timings were measured when the replay cache was built. Replay serve is the live time to present one cached snapshot — not perception or mapping work.</p>{:else}{#each [['Perception',telemetry.latency_ms?.perception],['Bridge / IPC',telemetry.latency_ms?.ipc],['C++ mapping',telemetry.latency_ms?.mapping],['Visualization preparation',telemetry.latency_ms?.visualization],[`Renderer${isRenderStale(render,now)?' · STALE':''}`,render.latency_ms],...Object.entries(telemetry.perception_stages_ms??{}).filter(([k])=>MOTION_FEATURE_ENABLED||k!=='temporal')] as [label,value]}<div class="data-row"><span>{label}</span><b>{format(value,2)}</b></div>{/each}<p class="hint">Renderer values come from the Map viewport (~1 s Three.js window). Last update: {render?.updated_at?new Date(render.updated_at).toLocaleTimeString(undefined,{hour12:false}):'—'}{render?.updated_at?` (${formatRenderAge(render)})`:''}; values persist after leaving Map and are marked stale off-Map.</p>{/if}</section></div>
    <section class="card perception-status"><h3>Perception evidence <span>{frame?.metadata.dataset??'NO FRAME'}</span></h3><div class="stage-grid">{#each perceptionStages(frame) as stage}<div class="stage-item"><span>{stage.label}</span><strong class:stage-available={stage.status==='available'||stage.status==='model'||stage.status==='ground_truth'} class:stage-unavailable={stage.status==='unavailable'||stage.status==='invalid'}>{stage.status}</strong><small>{format(stage.latency,2)} ms</small></div>{/each}</div><p class="hint">Status is reported by the active pipeline; unavailable and skipped evidence is never rendered as measured data.</p></section>
    <div class="two-columns"><section class="card"><h3>Map allocation</h3>{#each mapActivity(telemetry) as [label,value]}<div class="data-row"><span>{label}</span><b>{label.includes('bytes')?mb(value):format(value,label.includes('second')?2:0)}</b></div>{/each}<p class="hint">{MEMORY_DOMAIN_NOTE} Map allocation shows live C++ snapshot bytes; compare only within this card.</p></section><section class="card"><h3>Resource governor <span>{telemetry.governor?.state??'unavailable'}</span></h3><label for="governor-override">Manual override</label><select id="governor-override" aria-label="Governor override" value={governorOverride} title={busy?'Governor control unavailable while a command is running.':!status.frames?'Configure a dataset session before overriding the governor.':'Manual governor override. Backend state is shown above.'} disabled={!playbackEnabled()} onchange={event=>{void setGovernor(event.currentTarget.value);}}><option value="automatic">Automatic</option><option value="disabled">Disabled (debug)</option><option value="conserve">Conserve resources</option></select><div class="data-row"><span>Queue depth</span><b>{format(telemetry.queue_depth,0)}</b></div><div class="data-row"><span>Dropped frames</span><b>{format(telemetry.dropped_frames,0)}</b></div><div class="data-row"><span>Visualization superseded</span><b>{format(telemetry.visualization_dropped,0)}</b></div><div class="data-row"><span>Desktop updates superseded</span><b>{format(desktop.ui_visualization_dropped,0)}</b></div>{#if desktop.ui_visualization_dropped==null}<p class="hint">Desktop shell counter unavailable — this shell emits no desktop_telemetry (Tauri).</p>{/if}<pre>{JSON.stringify(telemetry.governor?.budget??{budget:'unavailable'},null,2)}</pre></section></div>
   </div>
  {:else if workspace==='Benchmarks'}
   <div class="workspace-scroll">
   {#if report&&(benchmarkPhase==='running'||benchmarkPhase==='loading')}<div class="notice" role="status">{benchmarkCached?'A cached benchmark report is loading':`A new benchmark is ${benchmarkPhase==='running'?'running':'loading'}`}; the comparison below is still the previous report.</div>{/if}
   {#if report}<ComparisonEvidence {report} meta={reportMeta} />{/if}
   <section class="card runtime-actions"><h3>Session validation <span>{validationState.toUpperCase()}</span></h3><p class="hint">Runs the configured real dataset frame through perception and the mapper. It is a live smoke validation, not a replacement for repository CI.</p><button class="primary" disabled={busy||!sessionActive(status)} onclick={runValidation}>Run session validation</button>{#if validationResult}<table><tbody>
      <tr><td>Result</td><td><strong>{String(validationResult.status??validationState).toUpperCase()}</strong> (real validator — never fabricated)</td></tr>
      <tr><td>Dataset / sequence</td><td>{validationResult.dataset??status.dataset??'—'} / {validationResult.sequence??status.sequence??'—'}</td></tr>
      <tr><td>Frame / points</td><td>{validationResult.frame??'—'} / {format(validationResult.points,0)}</td></tr>
      <tr><td>Semantic / ground / terrain</td><td>{validationResult.semantic??'—'} / {validationResult.ground??'—'} / {validationResult.terrain??'—'}</td></tr>
      <tr><td>Map</td><td>{validationResult.map??'—'}</td></tr>
      <tr><td>Policy</td><td>{labels[status.policy]??status.policy??'—'}</td></tr>
      <tr><td>Elapsed</td><td>{format(validationResult.elapsed_ms,1)} ms</td></tr>
      <tr><td>Commit / hardware</td><td>{info.commit??'Not reported by this desktop build'} / {info.platform??'Unavailable'}</td></tr>
     </tbody></table><details><summary>Raw validator output</summary><pre>{JSON.stringify(validationResult,null,2)}</pre></details>{/if}</section>
   <div class="page-intro"><div><h2>Quality has a resource cost.</h2><p>Compare all four policies using the same report schema as CI.</p></div><span class="chip" title={measurementDisplay(benchmarkState).sub}>{measurementDisplay(benchmarkState).label}</span>{#if reportMeta?.cacheLabel}<span class="chip" title="Served from the local benchmark cache: every result-affecting input (selection, perception config, benchmark binary, source commit, host) matches the original run. These are the original measurements, not a new run.">{reportMeta.cacheLabel}</span>{/if}</div><section class="card benchmark-controls"><div><label for="benchmark-count">Frames</label><input id="benchmark-count" type="number" min="1" max={plan?.sequenceFrames??1} value={plan?.count??''} disabled={!plan||benchmarkPhase==='running'} oninput={event=>{benchmarkInput={...benchmarkInput,frames:inputNumber(event.currentTarget.value)};}}/></div><div><label for="benchmark-warmup">Warm-up frames</label><input id="benchmark-warmup" type="number" min="0" max={Math.max(0,(plan?.count??1)-1)} value={plan?.warmup??''} disabled={!plan||benchmarkPhase==='running'} oninput={event=>{benchmarkInput={...benchmarkInput,warmup:inputNumber(event.currentTarget.value)};}}/></div><div><label for="benchmark-repetitions">Repetitions</label><input id="benchmark-repetitions" type="number" min="1" max="20" value={plan?.repetitions??''} disabled={!plan||benchmarkPhase==='running'} oninput={event=>{benchmarkInput={...benchmarkInput,repetitions:inputNumber(event.currentTarget.value)};}}/></div><p class="hint benchmark-frames-hint">{plan?plan.hint:'Open a dataset session to choose frames.'}</p><button class="primary" disabled={busy||!plan||benchmarkPhase==='running'||benchmarkPhase==='loading'} onclick={()=>runBenchmark()}>Run four-policy benchmark</button>{#if reportMeta?.cacheLabel}<button disabled={busy||!plan||benchmarkPhase==='running'||benchmarkPhase==='loading'} title="Remeasure all four policies now and refresh the cache entry." onclick={()=>runBenchmark(true)}>Re-run (ignore cache)</button>{/if}{#if benchmarkPhase==='running'}<button onclick={cancelBenchmark}>Cancel benchmark</button>{/if}<button onclick={()=>action(async()=>{const loaded=await window.veyra.openReport();if(loaded){const accepted=acceptBenchmarkReport(loaded,'loaded');previousReport=report;setReport(accepted);}})}>Open report</button><button disabled={!report} onclick={()=>action(async()=>{const saved=await window.veyra.exportReport(report!);confirmSaved(saved,'Benchmark report exported.','Benchmark export cancelled — no file written.');})}>Export JSON</button><button onclick={()=>action(async()=>{const loaded=await window.veyra.openReport();if(loaded)previousReport=acceptBenchmarkReport(loaded,'loaded').report;})}>Compare previous run</button></section>
    {#if benchmarkPhase==='running'||benchmarkPhase==='loading'}<section class="card benchmark-progress" role="status" aria-live="polite"><Icon name="loader" size={20}/><div><strong>{benchmarkPhase==='loading'?'Loading the complete report…':benchmarkCached?'Loading the cached four-policy measurement…':benchmarkProgressText(benchmarkProgress)}</strong><small>Elapsed {elapsedText(benchmarkStartedAt===null?0:(now-benchmarkStartedAt)/1000)} · playback is paused until the benchmark finishes</small></div></section>{/if}
    {#if report}{#if previousReport}<section class="card"><h3>Previous run comparison</h3><table><thead><tr><th>Policy</th><th>Current map p95 ↓</th><th>Previous map p95 ↓</th><th>Current elevation RMSE ↓</th><th>Previous elevation RMSE ↓</th></tr></thead><tbody>{#each qualityResourceRows(report) as row}{@const previous=previousRow(row.policy)}<tr><td>{labels[row.policy]??row.policy}</td><td>{tailMs(row.mapP95Ms,row.p95Reliable)}</td><td>{previous?tailMs(previous.mapP95Ms,previous.p95Reliable):'—'}</td><td>{row.rmseM===null?'—':format(row.rmseM,4)+' m'}</td><td>{previous?.rmseM==null?'—':format(previous.rmseM,4)+' m'}</td></tr>{/each}</tbody></table></section>{/if}<details class="card"><summary>Full benchmark artifact</summary><pre>{JSON.stringify(report,null,2)}</pre></details>{:else}<div class="blank-card" role="status"><Icon name={benchmarkPhase==='running'||benchmarkPhase==='loading'?'loader':'file'} size={32}/><h2>{benchmarkPhase==='running'&&benchmarkCached?'Loading the cached four-policy measurement…':benchmarkPhase==='running'?'Measuring all four policies…':benchmarkPhase==='loading'?'Loading the complete report…':benchmarkPhase==='failed'?'Benchmark failed':'No benchmark loaded'}</h2><p>{benchmarkPhase==='running'?'Uniform5, Uniform40, DistanceLOD and UtilityLOD replay the same frames in turn. Playback is paused until it finishes.':benchmarkPhase==='loading'?'The run finished; its artifact is being read with full provenance.':benchmarkPhase==='failed'?'No measurement was produced. The error above explains why; nothing below is fabricated.':'Configure a dataset session, then run a measured comparison.'}<br/>Existing JSON artifacts can be opened at any time.</p></div>{/if}
   </div>
  {:else}
   <SessionSetup {catalog} {status} {config} bind:configText {dataset} {sequence} {preset} {busy}
    onDataset={selectDataset} onSequence={selectSequence} onConfig={updateConfig}
    onPreset={value=>{preset=value;applyPreset();}} {chooseDataset} openPreview={openDirect}
    {importConfig} validateConfig={()=>action(async()=>{await window.veyra.validateConfig(JSON.parse(configText));notice='Configuration is valid.';})}
    saveConfig={()=>action(async()=>{const saved=await window.veyra.saveConfig(JSON.parse(configText));confirmSaved(saved,'Preset saved.','Preset save cancelled — no file written.');})}
    {stopRuntime} {restartRuntime}/>

  {/if}
 </main>
</div>
