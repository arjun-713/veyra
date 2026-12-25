import {validateVisualization, type WireFrame} from '../core.ts';

/** Throws when a frame is malformed or from another version. */
export function acceptFrame(next:WireFrame):void {
 // v3 is the first layout that carries everything the map draws.
 if(next.metadata.schema_version!==3)throw new Error('The interface and the runtime are from different versions. Reinstall Veyra.');
 validateVisualization(next.metadata,next.payload);
 if(next.metadata.cells.offset<next.metadata.points.offset+next.metadata.points.count*next.metadata.points.stride)throw new Error('Visualization sections overlap');
}
