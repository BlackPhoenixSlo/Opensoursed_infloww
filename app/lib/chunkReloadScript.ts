import {
  CHUNK_RELOAD_COOLDOWN_MS, CHUNK_RELOAD_COUNT_KEY, CHUNK_RELOAD_GUARD_KEY, CHUNK_RELOAD_MAX, STALE_CHUNK_MESSAGES,
} from "@/lib/chunkReload";
import { RELOAD_CAUSE_KEY } from "@/lib/reloadCause";

// Inline, not a component: the stale chunk is often the layout chunk itself. Max 3 reloads/session, 60s cooldown, bail if sessionStorage is blocked (no reload loop).
export const CHUNK_ERROR_BOOT_SCRIPT = `
(function(){
  var GUARD='${CHUNK_RELOAD_GUARD_KEY}',COUNT='${CHUNK_RELOAD_COUNT_KEY}',CAUSE='${RELOAD_CAUSE_KEY}',MAX=${CHUNK_RELOAD_MAX},COOL=${CHUNK_RELOAD_COOLDOWN_MS},MSGS=${JSON.stringify(STALE_CHUNK_MESSAGES)};
  function stale(e){if(!e)return false;if(e.name==='ChunkLoadError')return true;var m=e.message||'';
    for(var i=0;i<MSGS.length;i++)if(m.indexOf(MSGS[i])>=0)return true;return false;}
  function reload(){try{var s=sessionStorage.getItem(GUARD);if(s&&Date.now()-Number(s)<COOL)return;
    var c=Number(sessionStorage.getItem(COUNT)||'0');if(c>=MAX){console.warn('[chunk-reloader] reload cap reached');return;}
    sessionStorage.setItem(GUARD,String(Date.now()));sessionStorage.setItem(COUNT,String(c+1));sessionStorage.setItem(CAUSE,'chunk_error@'+Date.now());}catch(_){return;}
    location.reload();}
  addEventListener('error',function(ev){if(stale(ev.error)||stale({message:ev.message}))reload();});
  addEventListener('unhandledrejection',function(ev){if(stale(ev.reason))reload();});
})();
`;
