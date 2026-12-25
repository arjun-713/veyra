import type {Json} from '../core';
import {profileOf,suited,type Profile,type ProfileId} from './profiles';
import {RATES} from './player';

const KEY='veyra.settings';
/** How this person likes Veyra to look and run, kept between visits. */
export class Settings {
 profile=$state<'auto'|ProfileId>('auto');
 /** Null follows the profile. */
 fps=$state<number|null>(null);
 outlines=$state(false);
 rings=$state(true);

 constructor(){
  try{
   const saved=JSON.parse(localStorage.getItem(KEY)??'{}');
   if(saved.profile==='auto'||profileOf(saved.profile).id===saved.profile)this.profile=saved.profile;
   if(RATES.includes(saved.fps))this.fps=saved.fps;
   if(typeof saved.outlines==='boolean')this.outlines=saved.outlines;
   if(typeof saved.rings==='boolean')this.rings=saved.rings;
  }catch{/* first run, or storage is off */}
 }
 save():void{
  try{localStorage.setItem(KEY,JSON.stringify({profile:this.profile,fps:this.fps,outlines:this.outlines,rings:this.rings}));}catch{/* a convenience */}
 }
 resolve(catalog:Json|null):Profile{return this.profile==='auto'?suited(catalog):profileOf(this.profile);}
}
