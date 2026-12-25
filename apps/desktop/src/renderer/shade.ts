// Soft contact shading and a cast sun shadow for the drawn map. The map is a
// height field, so a coarse grid of column tops is enough: no shadow maps, and
// it stays cheap on integrated graphics. Display only.
const CELL_M=.5,SIDE=440,STEPS=9,MARGIN=10;
/** Horizontal direction towards the sun (world x, y) and rise per metre. */
export const SUN={x:.62,y:.78,rise:.62};

/** How much something this much taller, right beside it, darkens a surface. */
const lean=(rise:number)=>rise<=0?0:rise>=1.4?1:rise/1.4;

export class ShadeGrid {
 private readonly tops=new Float32Array(SIDE*SIDE);
 private left=0;
 private bottom=0;

 begin(x:number,y:number):void{
  this.tops.fill(-Infinity);
  this.left=x-SIDE*CELL_M/2;this.bottom=y-SIDE*CELL_M/2;
 }
 private at(x:number,y:number):number{
  const column=Math.floor((x-this.left)/CELL_M),row=Math.floor((y-this.bottom)/CELL_M);
  return column<0||row<0||column>=SIDE||row>=SIDE?-1:row*SIDE+column;
 }
 raise(x:number,y:number,top:number):void{const i=this.at(x,y);if(i>=0&&top>this.tops[i])this.tops[i]=top;}

 /** Light reaching a surface at height z: 1 in the open, 0 fully shaded. */
 light(x:number,y:number,z:number):number{
  const {tops}=this,u=(x-this.left)/CELL_M,v=(y-this.bottom)/CELL_M;
  // Everything looked at is within ten cells; outside that border is open.
  if(!(u>=MARGIN&&v>=MARGIN&&u<SIDE-MARGIN&&v<SIDE-MARGIN))return 1;
  let sun=0;
  for(let step=1;step<=STEPS&&sun<1;step++){
   const lit=(tops[((v+SUN.y*step)|0)*SIDE+((u+SUN.x*step)|0)]-z-step*CELL_M*SUN.rise)*2;
   if(lit>sun)sun=lit;
  }
  const row=(v|0)*SIDE,column=u|0,low=z+.15;
  const near=lean(tops[row+((u+1.4)|0)]-low)+lean(tops[row+((u-1.4)|0)]-low)
   +lean(tops[((v+1.4)|0)*SIDE+column]-low)+lean(tops[((v-1.4)|0)*SIDE+column]-low);
  return 1-Math.min(1,sun*.62+near*.1);
 }
}
