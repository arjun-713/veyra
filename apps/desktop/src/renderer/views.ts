// What the map can show, in the words the interface uses. Colours sit on
// near-black: ground recedes, things a vehicle could hit stand out.
import type {Json} from '../core.ts';
import {column,LAYERS,ROW,type CellField} from './cell-field.ts';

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
const groupOf=new Map(objectGroups.flatMap((group,index)=>group.classes.map(id=>[id,index] as const)));
const UNKNOWN=objectGroups.length-1;

const DRIVABLE=hex('#1fae88'),BLOCKED=hex('#f0523d'),UNSURE=hex('#3a4552');
const MOVING=hex('#ff7a2e'),STILL=hex('#4a90f0'),FIXED=hex('#2c3642');
const DETAIL=['#8df0ff','#29b9d6','#17748f','#174456'].map(hex);
export const cellSizes=['5 cm','10 cm','20 cm','40 cm'];
const LOW=hex('#4a90f0'),MIDDLE=hex('#414d5b'),HIGH=hex('#ff9a55');
const HEIGHTS=[{name:'3 m below',color:LOW},{name:'Level with the road',color:MIDDLE},{name:'3 m above',color:HIGH}];
/** Views coloured by a scale rather than by a category. */
export const isScale=(view:View)=>view==='height'||view==='scan';
const blend=(a:RGB,b:RGB,t:number):RGB=>[a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t,a[2]+(b[2]-a[2])*t];
export const MOVING_THRESHOLD=.5;

/** Colour of a height in metres relative to the road under the vehicle. */
export function heightColor(metres:number):RGB{
 const t=Math.max(-1,Math.min(1,metres/3));
 return t<0?blend(MIDDLE,LOW,-t):blend(MIDDLE,HIGH,t);
}

/** Same limit as the mapper's vehicle profile: higher than this is no step. */
export const STEP_M=.12;
/** 0 drivable, 1 blocked, 2 unknown. The cell's evidence is an average over its
 * returns, so many ground hits can outvote the car standing on them. Whatever
 * stands higher than a step blocks the cell regardless. */
export function drivability(evidence:number,standing:number):0|1|2{
 if(standing>STEP_M||evidence<0)return 1;
 return evidence>0?0:2;
}

/** The legend entry a 17-value map cell belongs to, or -1 for a scale.
 * `standing` is the height of what stands in it. */
export function legendIndex(view:View,row:ArrayLike<number>,at=0,standing=0):number{
 const id=row[at+4];
 if(view==='objects'||view==='scan')return groupOf.get(id)??UNKNOWN;
 if(view==='drivable')return drivability(row[at+7],standing);
 if(view==='moving')return id>=1&&id<=8?(row[at+5]>=MOVING_THRESHOLD?0:1):2;
 if(view==='detail')return Math.max(0,Math.min(3,Math.round(Math.log2(row[at+3]/.05))));
 return -1;
}

export const legends:Record<View,{name:string;color:RGB}[]>={
 objects:objectGroups,
 drivable:[{name:'Drivable',color:DRIVABLE},{name:'Blocked',color:BLOCKED},{name:'Unknown',color:UNSURE}],
 moving:[{name:'Moving',color:MOVING},{name:'Could move, now still',color:STILL},{name:'Everything else',color:FIXED}],
 detail:cellSizes.map((name,i)=>({name,color:DETAIL[i]})),
 height:HEIGHTS,
 scan:HEIGHTS,
};

export function cellColor(view:View,row:ArrayLike<number>,at:number,road:number,base:number,standing:number):RGB{
 if(view==='height')return heightColor(base+standing-road);
 return legends[view==='scan'?'objects':view][legendIndex(view,row,at,standing)].color;
}

/** Share of the shown cells in each legend entry. */
export function legendShares(view:View,field:CellField):number[]{
 const {rows,layers,count}=field;
 const totals=legends[view].map(()=>0);
 if(isScale(view)||!count)return totals;
 for(let i=0;i<count;i++)totals[legendIndex(view,rows,i*ROW,column(rows[i*ROW+2],layers,i*LAYERS).height)]++;
 return totals.map(value=>value/count);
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

export interface Spot {title:string;facts:[string,string][]}
const metres=(value:number)=>`${value.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2})} m`;
/** Plain description of one clicked cell. Missing evidence is left out. */
export function describeCell(row:ArrayLike<number>,layers:ArrayLike<number>,pose:ArrayLike<number>|null):Spot{
 const facts:[string,string][]=[];
 const id=row[4],{height}=column(row[2],layers);
 facts.push(['Drivable',['Yes','No','Unknown'][drivability(row[7],height)]]);
 if(id>=1&&id<=8)facts.push(['Moving',row[5]>=MOVING_THRESHOLD?'Yes':'No']);
 if(pose)facts.push(['Distance',`${Math.hypot(row[0]-pose[3],row[1]-pose[7]).toFixed(1)} m`]);
 facts.push(['Cell size',`${Math.round(row[3]*100)} cm`]);
 if(height>0)facts.push(['Height',metres(height)]);
 if(Number.isFinite(row[13]))facts.push(['LiDAR points',Math.round(row[13]).toLocaleString()]);
 if(id>0&&Number.isFinite(row[9]))facts.push(['Label confidence',`${Math.round(row[9]*100)}%`]);
 return {title:classNames[id]??'Unknown',facts};
}
