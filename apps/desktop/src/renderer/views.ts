// What the map can show, in the words the interface uses. Colours sit on
// near-black: ground recedes, things a vehicle could hit stand out.
import type {Json} from '../core.ts';
import {DRIVABLE_AT,LEVEL_AT,MOVING_AT,isMover,unpack,type Picture} from './cell-field.ts';

export type View='scan'|'objects'|'drivable'|'moving'|'detail'|'height';
export type RGB=readonly [number,number,number];
const hex=(value:string):RGB=>[1,3,5].map(i=>parseInt(value.slice(i,i+2),16)/255) as unknown as RGB;
export const css=(c:RGB)=>`rgb(${c.map(v=>Math.round(v*255)).join(' ')})`;

export const views:{id:View;name:string;about:string}[]=[
 {id:'objects',name:'Objects',about:''},
 {id:'drivable',name:'Drivable',about:'Flat and clear enough to drive on, sidewalks included'},
 {id:'moving',name:'Moving',about:''},
 {id:'detail',name:'Detail',about:'Size of each map cell'},
 {id:'height',name:'Height',about:''},
 {id:'scan',name:'Raw scan',about:'The newest scan, coloured by height'},
];

export const classNames=['Unknown','Car','Bicycle','Motorcycle','Truck','Other vehicle','Person','Cyclist','Motorcyclist','Road','Parking','Sidewalk','Other ground','Building','Fence','Vegetation','Trunk','Terrain','Pole','Traffic sign'];
export const objectGroups:{name:string;color:RGB;classes:number[]}[]=[
 {name:'Road',color:hex('#3d4c5e'),classes:[9,10]},
 {name:'Sidewalk and other ground',color:hex('#6d6352'),classes:[11,12,17]},
 {name:'Vehicles',color:hex('#f0553a'),classes:[1,4,5]},
 {name:'People and riders',color:hex('#a071f2'),classes:[6,7,8]},
 {name:'Bicycles and motorcycles',color:hex('#d98a1c'),classes:[2,3]},
 {name:'Buildings and fences',color:hex('#6f8198'),classes:[13,14]},
 {name:'Vegetation',color:hex('#2f9e6e'),classes:[15,16]},
 {name:'Poles and signs',color:hex('#d3b22a'),classes:[18,19]},
 {name:'Unknown',color:hex('#29323d'),classes:[0]},
];

const DRIVABLE=hex('#1fae88'),BLOCKED=hex('#f0523d'),UNSURE=hex('#3a4552');
const MOVING=hex('#ff7a2e'),STILL=hex('#4a90f0'),FIXED=hex('#2c3642');
const DETAIL=['#8df0ff','#29b9d6','#17748f','#174456'].map(hex);
export const cellSizes=['5 cm','10 cm','20 cm','40 cm'];
const LOW=hex('#4a90f0'),MIDDLE=hex('#414d5b'),HIGH=hex('#ff9a55');
const HEIGHTS=[{name:'3 m below',color:LOW},{name:'Level with the road',color:MIDDLE},{name:'3 m above',color:HIGH}];
/** Views coloured by a scale rather than by a category. */
export const isScale=(view:View)=>view==='height'||view==='scan';

export const legends:Record<View,{name:string;color:RGB}[]>={
 objects:objectGroups,
 drivable:[{name:'Drivable',color:DRIVABLE},{name:'Blocked',color:BLOCKED},{name:'Unknown',color:UNSURE}],
 moving:[{name:'Moving',color:MOVING},{name:'Could move, now still',color:STILL},{name:'Everything else',color:FIXED}],
 detail:cellSizes.map((name,i)=>({name,color:DETAIL[i]})),
 height:HEIGHTS,
 scan:HEIGHTS,
};

/** Colour per value the drawing looks up: the class in Objects, else the
 * cell's drivability, movement or size. */
export const palette=(view:View):RGB[]=>view==='objects'
 ?classNames.map((_,id)=>objectGroups.find(group=>group.classes.includes(id))!.color)
 :legends[view].map(entry=>entry.color);
export const heightColors=HEIGHTS.map(entry=>entry.color);

/** Share of the shown cells in each legend entry, from the picture's tally. */
export function legendShares(view:View,tally:ArrayLike<number>,cells:number):number[]{
 if(isScale(view)||!cells)return legends[view].map(()=>0);
 if(view==='objects')return objectGroups.map(group=>group.classes.reduce((sum,id)=>sum+tally[id],0)/cells);
 const at=view==='drivable'?DRIVABLE_AT:view==='moving'?MOVING_AT:LEVEL_AT;
 return legends[view].map((_,i)=>tally[at+i]/cells);
}

export const policies:{id:string;name:string;about:string}[]=[
 {id:'distance_lod',name:'Finer near the vehicle',about:'5 cm cells up close, 40 cm beyond 60 m'},
 {id:'utility_lod',name:'Finer near, and on important objects',about:'Extra detail on vehicles, people and rough ground'},
 {id:'uniform5',name:'5 cm everywhere',about:'Most detail, most memory'},
 {id:'uniform40',name:'40 cm everywhere',about:'Least memory, small objects blur'},
];
export const policyName=(id:unknown)=>policies.find(policy=>policy.id===id)?.name??'Unknown';

export interface Stage {name:string;ms:number}
/** Time spent on a frame when the map was built, in processing order. */
export function frameTiming(recorded:Json|null|undefined):{stages:Stage[];totalMs:number}|null{
 const timing=recorded?.perception_timings_ms,map=recorded?.map_update_ms;
 if(!timing||typeof map!=='number')return null;
 const names:[string,string][]=[['semantic','Recognise objects'],['ground','Find the ground'],['terrain','Judge drivability'],['temporal','Track movement']];
 const stages=names.map(([id,name])=>({name,ms:typeof timing[id]==='number'?timing[id] as number:0}));
 stages.push({name:'Update the map',ms:map});
 const total=typeof timing.total==='number'?timing.total:stages.slice(0,-1).reduce((sum,stage)=>sum+stage.ms,0);
 return {stages,totalMs:total+map};
}

export interface Spot {title:string;facts:[string,string][];x:number;z:number;base:number;height:number;size:number}
const metres=(value:number)=>`${value.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2})} m`;
/** Plain description of one clicked cell. Missing evidence is left out. */
export function describeCell({place,tall,kind,points}:Omit<Picture,'spots'>,slot:number,pose:ArrayLike<number>|null):Spot{
 const at=slot*4,x=place[at],z=place[at+2],size=place[at+3],height=tall[slot],id=kind[at],state=unpack(kind[at+1]);
 const facts:[string,string][]=[['Drivable',['Yes','No','Unknown'][state.drivable]]];
 if(isMover(id))facts.push(['Moving',state.moving===0?'Yes':'No']);
 if(pose)facts.push(['Distance',`${Math.hypot(x-pose[3],-z-pose[7]).toFixed(1)} m`]);
 facts.push(['Cell size',`${Math.round(size*100)} cm`]);
 if(height>0)facts.push(['Height',metres(height)]);
 if(Number.isFinite(points[slot]))facts.push(['LiDAR points',Math.round(points[slot]).toLocaleString()]);
 if(id>0)facts.push(['Label confidence',`${Math.round(kind[at+3]/2.55)}%`]);
 return {title:classNames[id]??'Unknown',facts,x,z,base:place[at+1],height,size};
}
