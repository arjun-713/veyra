// Pure rules behind opening a recording: what is offered, what is sent.
import type {Json} from '../core.ts';
import type {Profile} from './profiles.ts';

export interface Choice {scene:string;neural:boolean;policy:string}
export interface Recent {root:string;dataset:string;name:string}

export const formats:[string,string][]=[['semanticposs','SemanticPOSS'],['semantickitti','SemanticKITTI'],['rellis3d','RELLIS-3D'],['generic','Veyra manifest.json']];
const names:Record<string,string>={pandaset:'PandaSet',...Object.fromEntries(formats)};
export const recordingName=(name:unknown)=>typeof name==='string'?names[name]??name:'Recording';

export const scenes=(catalog:Json|null):Json[]=>(catalog?.sequences??[]).filter((scene:Json)=>scene.frames>0);
export const sceneOf=(catalog:Json|null,id:string):Json|null=>scenes(catalog).find(scene=>scene.id===id)??null;
/** Scenes the network never trained on: the only fair test of its accuracy. */
export const unseen=(catalog:Json|null):string[]=>{
 const known=new Set(catalog?.neural?.unseen??[]);
 return scenes(catalog).map(scene=>scene.id).filter(id=>known.has(id));
};

/** The network when it can run, on a scene it has not seen; else the labels. */
export function defaultChoice(catalog:Json):Choice{
 const neural=catalog.neural?.available===true;
 const scene=(neural?unseen(catalog)[0]:undefined)??scenes(catalog)[0]?.id??'';
 return {scene,neural,policy:'distance_lod'};
}

export function hasLabels(catalog:Json|null,id:string):boolean{const scene=sceneOf(catalog,id);return !!scene&&scene.labels>0;}

/** Why the map cannot be built yet, or null when it can. */
export function blocker(catalog:Json|null,choice:Choice):string|null{
 if(!sceneOf(catalog,choice.scene))return 'Choose a scene.';
 if(!choice.neural&&!hasLabels(catalog,choice.scene))return 'This scene has no labels, so it needs the neural network.';
 return null;
}

export const SENSOR_HZ=10;
export function configuration(catalog:Json,choice:Choice,profile:Profile):Json{
 return {
  preset:profile.preset,dataset:catalog.dataset,dataset_root:catalog.root,sequence:choice.scene,
  pipeline:{semantic:choice.neural?{mode:'waffleiron',point_spacing_m:profile.spacing_m}:{mode:'ground_truth'}},
  map:{policy:choice.policy},
  playback:{fps:SENSOR_HZ,speed:1,full_sequence:true},
  visualization:{point_budget:profile.points,cell_budget:profile.cells,update_hz:15,max_in_flight:1},
 };
}

/** Seconds left, once there is enough progress to extrapolate from. */
export function remaining(done:number,frames:number,since:{done:number;at:number}|null,now:number):number|null{
 if(!since||done-since.done<2||now<=since.at)return null;
 return (now-since.at)/1000/(done-since.done)*(frames-done);
}
export function duration(seconds:number):string{
 const whole=Math.max(1,Math.round(seconds));
 return whole<60?`${whole} s`:`${Math.floor(whole/60)} min ${String(whole%60).padStart(2,'0')} s`;
}

export function remember(recents:Recent[],next:Recent):Recent[]{
 return [next,...recents.filter(item=>item.root!==next.root)].slice(0,4);
}

/** What went wrong and what to do, ahead of the technical message. */
export function explainError(message:string):{title:string;action:string}{
 const table:[RegExp,string,string][]=[
  [/not answering|bridge|connection/i,'Veyra lost its connection','Check that the Veyra server is still running, then reload this page.'],
  [/segmentation model is not installed|checkpoint|torch/i,'The neural network cannot start','Use the recording\'s own labels, or install the network as described in the documentation.'],
  [/model does not understand|supports only/i,'The network does not know this sensor','Use the recording\'s own labels for this recording.'],
  [/No space left|disk/i,'The disk is full','Free some space, then build the map again.'],
  [/No supported frames|manifest|not a folder|dataset root|identify the format/i,'No recording found there','Choose the folder that contains the recording\'s scenes.'],
  [/exited|timed out|not running|mapper/i,'The map engine stopped','Build the map again. If it stops again, save a problem report.'],
 ];
 const known=table.find(([pattern])=>pattern.test(message));
 return known?{title:known[1],action:known[2]}:{title:'That did not work','action':'Try again. If it keeps failing, save a problem report.'};
}
