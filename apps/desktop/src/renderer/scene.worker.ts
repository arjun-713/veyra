import {pictureBuffers} from './cell-field.ts';
import {SceneBuilder,type Job} from './scene.ts';

const builder=new SceneBuilder(),scope=self as unknown as {onmessage:((event:MessageEvent<Job>)=>void)|null;postMessage(value:unknown,transfer:Transferable[]):void};
scope.onmessage=event=>{
 const scene=builder.run(event.data);
 if(scene)scope.postMessage(scene,pictureBuffers(scene.picture));
};
