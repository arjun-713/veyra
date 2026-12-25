import {validateVisualization, type WireFrame} from '../core.ts';

/** Whether a frame may replace the one on screen. Throws when it is malformed. */
export function acceptFrame(next:WireFrame,current:WireFrame|null):boolean {
 // v3 is the first layout that carries everything the map draws.
 if(next.metadata.schema_version!==3)throw new Error('The interface and the runtime are from different versions. Reinstall Veyra.');
 validateVisualization(next.metadata,next.payload);
 if(next.metadata.cells.offset<next.metadata.points.offset+next.metadata.points.count*next.metadata.points.stride)throw new Error('Visualization sections overlap');
 return !current || next.metadata.generation>=current.metadata.generation;
}
