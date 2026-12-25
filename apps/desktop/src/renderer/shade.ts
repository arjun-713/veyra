// Soft contact shading and a cast sun shadow for the drawn map. The map is a
// height field, so a coarse grid of column tops is enough: no shadow maps, and
// it stays cheap on integrated graphics. Display only.
const CELL_M=.5,SIDE=440,STEPS=9;
/** Horizontal direction towards the sun (world x, y) and rise per metre. */
export const SUN={x:.62,y:.78,rise:.62};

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
  let sun=0;
  for(let step=1;step<=STEPS&&sun<1;step++){
   const reach=step*CELL_M,i=this.at(x+SUN.x*reach,y+SUN.y*reach);
   if(i>=0)sun=Math.max(sun,(this.tops[i]-z-reach*SUN.rise)/.5);
  }
  let near=0;
  for(const [dx,dy] of [[1,0],[-1,0],[0,1],[0,-1]] as const){
   const i=this.at(x+dx*CELL_M*1.4,y+dy*CELL_M*1.4);
   if(i>=0)near+=Math.max(0,Math.min(1,(this.tops[i]-z-.15)/1.4));
  }
  return 1-Math.min(1,Math.max(0,sun)*.62+near*.1);
 }
}
