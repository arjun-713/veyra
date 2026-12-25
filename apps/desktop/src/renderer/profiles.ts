// How much a computer is asked to do, when building a map and when drawing it.
import type {Json} from '../core.ts';

export type ProfileId='quality'|'balanced'|'performance';
export interface Profile {
 id:ProfileId;name:string;about:string;
 /** Runtime preset; it also sets the mapper's memory and time limits. */
 preset:string;
 /** Points closer together than this are one point to the network. */
 spacing_m:number;
 points:number;cells:number;
 /** Scans kept on screen, screen pixels per page pixel, playback rate. */
 window:number;sharpness:number;fps:number;
}
export const profiles:Profile[]=[
 {id:'quality',name:'Quality',about:'For Apple silicon or an NVIDIA GPU with 16 GB of memory',preset:'Quality',spacing_m:.1,points:60_000,cells:70_000,window:40,sharpness:2,fps:60},
 {id:'balanced',name:'Balanced',about:'For most computers. The network is faster and slightly less accurate',preset:'Balanced',spacing_m:.2,points:40_000,cells:50_000,window:25,sharpness:1.5,fps:30},
 {id:'performance',name:'Performance',about:'For older or low-memory computers. Shows a shorter stretch of road',preset:'Performance',spacing_m:.2,points:20_000,cells:35_000,window:12,sharpness:1,fps:15},
];
export const profileOf=(id:unknown):Profile=>profiles.find(profile=>profile.id===id)??profiles[1];
/** What the runtime found suits this computer. */
export const suited=(catalog:Json|null):Profile=>profileOf(catalog?.computer?.profile);

/** Where the network will run, in a few words, and what is wrong with it. */
export function networkDevice(catalog:Json|null):{text:string;slow:boolean}{
 const computer=catalog?.computer,name=computer?.gpu??'the graphics card';
 if(computer?.network==='mps'||computer?.network==='cuda')return {text:`Runs on ${name}`,slow:false};
 return {text:computer?.gpu_unused?`${computer.gpu_unused} found, but the installed PyTorch cannot use it. Runs on the processor, very slowly`:'No supported graphics card. Runs on the processor, very slowly',slow:true};
}
