import type {Json,WireFrame} from './core';

/** What the interface needs from its host. The desktop shell (Tauri) and the
 * localhost server each implement it; no screen knows which one it runs on. */
export interface VeyraAPI {
 /** Runtime commands resolve with `{status, result}` and reject on failure. */
 command(command:string,args?:Json):Promise<Json>;
 configure(config:Json):Promise<Json>;
 /** Look inside a folder; `dataset` is a format, or `auto` to detect it. */
 inspect(dataset:string,root:string):Promise<Json>;
 /** The system's folder dialog. Absent where only `folders` can browse. */
 chooseFolder?():Promise<string|null>;
 folders?(path?:string):Promise<{path:string;parent:string|null;folders:string[];separator:string}>;
 /** Complete report of the measurement the runtime just announced. */
 report(path:string):Promise<Json>;
 diagnostics():Promise<Json>;
 /** Resolves false when the user cancels. */
 save(name:string,content:Blob):Promise<boolean>;
 onEvent(callback:(event:Json)=>void):()=>void;
 /** Newest scan of a map being built; scans may be skipped. */
 onFrame(callback:(frame:WireFrame)=>void):()=>void;
 /** One scan of the finished map, by position. */
 readFrame(position:number):Promise<WireFrame>;
}
declare global {interface Window {veyra?:VeyraAPI}}

export const CONNECTION_ERROR='veyra-connection-error';
export function reportConnectionError(error:unknown):void{
 window.dispatchEvent(new CustomEvent(CONNECTION_ERROR,{detail:error instanceof Error?error.message:String(error)}));
}
