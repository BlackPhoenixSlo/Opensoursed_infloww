import {
  CHUNK_RELOAD_COOLDOWN_MS, CHUNK_RELOAD_COUNT_KEY, CHUNK_RELOAD_GUARD_KEY, CHUNK_RELOAD_MAX, CHUNK_RELOAD_RESET_MS,
  STALE_CHUNK_MESSAGES,
} from "@/lib/chunkReload";
import { RELOAD_CAUSE_KEY } from "@/lib/reloadCause";

// Inline, not a component: the stale chunk is often the layout chunk itself. Max 3 reloads/session, 60s cooldown, bail if sessionStorage is blocked (no reload loop).
export const CHUNK_ERROR_BOOT_SCRIPT = `
(function(){
  var GUARD='${CHUNK_RELOAD_GUARD_KEY}',COUNT='${CHUNK_RELOAD_COUNT_KEY}',CAUSE='${RELOAD_CAUSE_KEY}',MAX=${CHUNK_RELOAD_MAX},COOL=${CHUNK_RELOAD_COOLDOWN_MS},RESET=${CHUNK_RELOAD_RESET_MS},MSGS=${JSON.stringify(STALE_CHUNK_MESSAGES)};
  function stale(e){if(!e)return false;if(e.name==='ChunkLoadError')return true;var m=e.message||'';
    for(var i=0;i<MSGS.length;i++)if(m.indexOf(MSGS[i])>=0)return true;return false;}
  function reload(){if(window.__oiReloadHeld&&window.__oiReloadHeld())return;
    try{var now=Date.now(),s=sessionStorage.getItem(GUARD),lm=s?Number(s):0;if(s&&now-lm<COOL)return;
    var rc=Number(sessionStorage.getItem(COUNT)||'0'),c=s&&now-lm>=RESET?0:rc;if(c>=MAX){console.warn('[chunk-reloader] reload cap reached');return;}
    sessionStorage.setItem(GUARD,String(now));sessionStorage.setItem(COUNT,String(c+1));sessionStorage.setItem(CAUSE,'chunk_error@'+now);}catch(_){return;}
    if(window.__oiFlushDrafts)try{window.__oiFlushDrafts();}catch(_){}
    location.reload();}
  addEventListener('error',function(ev){if(stale(ev.error)||stale({message:ev.message}))reload();});
  addEventListener('unhandledrejection',function(ev){if(stale(ev.reason))reload();});
})();
`;
