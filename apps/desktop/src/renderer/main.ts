import {mount} from 'svelte';
import '@fontsource/inter/400.css';
import '@fontsource/inter/500.css';
import '@fontsource/inter/600.css';
import '@fontsource/inter/700.css';
import './style.css';
import {normalizeNavigatorLocale} from '../locale';
import {createTauriAPI,runningInDesktop} from '../tauri-api';
import {createWebAPI} from '../web-api';

window.veyra=runningInDesktop()?createTauriAPI():createWebAPI();
normalizeNavigatorLocale();
void import('./App.svelte').then(({default:App})=>{
 mount(App,{target:document.getElementById('app')!});
});
