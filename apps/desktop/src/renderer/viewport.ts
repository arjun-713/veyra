// A host that has not been laid out (hidden workspace, first mount before
// layout) reports 0x0; sizing the renderer to it gives a 0-pixel canvas and a
// NaN aspect. Returns the size to apply, or null when it must be skipped.
export function drawableSize(width:number,height:number):{width:number;height:number}|null {
 if(!Number.isFinite(width)||!Number.isFinite(height))return null;
 const w=Math.floor(width),h=Math.floor(height);
 return w>=1&&h>=1?{width:w,height:h}:null;
}
