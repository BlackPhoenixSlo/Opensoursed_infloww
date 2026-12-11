import { RELOAD_CAUSE_KEY } from "@/lib/reloadCause";

// Inline, not a component: the stale chunk is often the layout chunk itself. Max 3 reloads/session, 60s cooldown, bail if sessionStorage is blocked (no reload loop).
export const CHUNK_ERROR_BOOT_SCRIPT = `
(function(){
  var GUARD='chatterly:chunk-reload-attempted',COUNT='chatterly:chunk-reload-count',CAUSE='${RELOAD_CAUSE_KEY}',MAX=3,COOL=60000;
  function stale(e){if(!e)return false;if(e.name==='ChunkLoadError')return true;var m=e.message||'';
    return m.indexOf('Loading chunk')>=0||m.indexOf('Failed to load chunk')>=0||m.indexOf('Failed to fetch dynamically imported module')>=0||m.indexOf('error loading dynamically imported module')>=0;}
  function reload(){try{var s=sessionStorage.getItem(GUARD);if(s&&Date.now()-Number(s)<COOL)return;
    var c=Number(sessionStorage.getItem(COUNT)||'0');if(c>=MAX){console.warn('[chunk-reloader] reload cap reached');return;}
    sessionStorage.setItem(GUARD,String(Date.now()));sessionStorage.setItem(COUNT,String(c+1));sessionStorage.setItem(CAUSE,'chunk_error@'+Date.now());}catch(_){return;}
    location.reload();}
  addEventListener('error',function(ev){if(stale(ev.error)||stale({message:ev.message}))reload();});
  addEventListener('unhandledrejection',function(ev){if(stale(ev.reason))reload();});
})();
`;
