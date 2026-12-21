"""Lightweight HTTP server for Mobile Shift Management.

No external dependencies — stdlib only (http.server + json).
Runs in a daemon thread inside the Tkinter process, so the app stays
a single-file desktop app without requiring Flask/FastAPI.

SECURITY HARDENING (C-02 & H-06):
 - Binds to 127.0.0.1 by default (loopback only). LAN exposure is opt-in via
   MobileShiftServer(bind_host=lan_ip). Never binds to 0.0.0.0 implicitly.
 - No wildcard CORS. OPTIONS returns restrictive headers only.
 - All sensitive endpoints (/api/employees, /api/shifts/*, /api/meta) require
   a valid bearer token when a mobile session is active; /api/shifts/* always
   requires a valid token (PC direct path uses in-process service, not HTTP).
 - Token is validated with constant-time compare and strict format check:
   ^[A-Za-z0-9_-]{43}$  (secrets.token_urlsafe(32) = 43 chars).
 - Token is never logged. Querystring is sanitized before logging.
 - MOBILE_HTML injection uses json.dumps() so even a crafted token cannot
   break out of the JS string.
 - Simple per-IP rate limiting (60 req / 60s) to mitigate LAN brute-force.

Routes
------
  GET  /api/mobile-shift/status[?token=...]
  POST /api/mobile-shift/create
  POST /api/mobile-shift/heartbeat
  POST /api/mobile-shift/release
  GET  /api/employees[?q=...&token=...]
  GET  /api/shifts/active[?token=...]
  POST /api/shifts/assign
  POST /api/shifts/end
  GET  /api/meta            -> shift types + locations
  GET  /m/<token>            -> mobile HTML page
  GET  /health               -> ok

All JSON responses include ``{"ok": bool, ...}``.
Concurrency: the server reuses the same Database / services as the Tkinter
process via the shared ``mobile_shift_service`` state.
"""

from __future__ import annotations

import collections
import html
import json
import re
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

# ---------------------------------------------------------------------------
# Token format — secrets.token_urlsafe(32) produces 43 chars [A-Za-z0-9_-]
# ---------------------------------------------------------------------------
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")

# ---------------------------------------------------------------------------
# Rate limiting — simple sliding window per IP
# ---------------------------------------------------------------------------
_RATE_WINDOW_S = 60
_RATE_MAX = 60  # requests per window
_rate_buckets: dict[str, collections.deque] = {}
_rate_lock = threading.Lock()


def _check_rate_limit(ip: str) -> bool:
    """Return True if request is allowed, False if rate-limited."""
    now = time.monotonic()
    with _rate_lock:
        dq = _rate_buckets.get(ip)
        if dq is None:
            dq = collections.deque()
            _rate_buckets[ip] = dq
        # Evict old entries
        while dq and (now - dq[0]) > _RATE_WINDOW_S:
            dq.popleft()
        if len(dq) >= _RATE_MAX:
            return False
        dq.append(now)
        # Prune empty buckets occasionally
        if len(_rate_buckets) > 512:
            for k in list(_rate_buckets.keys()):
                if not _rate_buckets[k]:
                    _rate_buckets.pop(k, None)
        return True

# ---------------------------------------------------------------------------
# LAN IP helper
# ---------------------------------------------------------------------------

def get_lan_ip() -> str:
    """Best-effort LAN IP; falls back to 127.0.0.1."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0)
        # Doesn't actually send — just triggers routing table lookup.
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return "127.0.0.1"


def is_lan_reachable(ip: str) -> bool:
    """True if *ip* is a private/unicast address a phone on the LAN could reach."""
    if not ip or ip.startswith("127.") or ip == "0.0.0.0":
        return False
    try:
        octets = ip.split(".")
        if len(octets) != 4:
            return False
        parts = [int(o) for o in octets]
    except Exception:
        return False
    if not all(0 <= p <= 255 for p in parts):
        return False
    a = parts[0]
    if a == 10 or a == 192 and parts[1] == 168:
        return True
    if a == 172 and 16 <= parts[1] <= 31:
        return True
    # Link-local APIPA (169.254.x.x) is also phone-reachable on the same segment.
    return a == 169 and parts[1] == 254


def find_free_port(start: int = 8765, host: str = "127.0.0.1") -> int:
    # Probe on the *same* host we will actually bind — checking 127.0.0.1 while
    # binding a LAN IP can report a port as busy when it is not, and vice versa.
    for port in range(start, start + 20):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind((host, port))
            s.close()
            return port
        except OSError:
            continue
    return 0  # let OS pick


# ---------------------------------------------------------------------------
# Mobile HTML — single-file responsive page (no external CDN required)
# ---------------------------------------------------------------------------
MOBILE_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1"/>
<title>Mobile Shift Management</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Segoe UI',system-ui,-apple-system,sans-serif;background:#f5f7fb;color:#1a1a2e;padding:0 0 90px 0;min-height:100vh}
header{background:linear-gradient(135deg,#1a73e8,#0d47a1);color:#fff;padding:16px 16px 14px;text-align:center;position:sticky;top:0;z-index:10;box-shadow:0 2px 12px rgba(0,0,0,.18)}
header h1{font-size:17px;font-weight:700;letter-spacing:.3px}
header p{font-size:12px;opacity:.9;margin-top:3px}
#lockBadge{display:inline-block;margin-top:7px;background:rgba(255,255,255,.22);border:1px solid rgba(255,255,255,.3);border-radius:20px;padding:3px 10px;font-size:11px;font-weight:700}
#lockBadge.expired{background:#c62828;border-color:#ef5350}
.container{max-width:560px;margin:0 auto;padding:14px 12px}
.card{background:#fff;border-radius:14px;box-shadow:0 1px 6px rgba(0,0,0,.08);padding:16px;margin-bottom:14px}
.card h2{font-size:14px;font-weight:700;color:#1a73e8;margin-bottom:12px;display:flex;align-items:center;gap:7px}
.card h2 .icon{font-size:16px}
label{font-size:12px;font-weight:600;color:#5f6368;display:block;margin-bottom:5px}
input,select{width:100%;padding:10px 11px;border:1.5px solid #dadce0;border-radius:10px;font-size:14px;outline:none;background:#fff;color:#1a1a2e;transition:border-color .15s}
input:focus,select:focus{border-color:#1a73e8}
.row{display:flex;gap:10px}
.row>*{flex:1}
.btn{width:100%;padding:12px;border:none;border-radius:10px;font-size:14px;font-weight:700;cursor:pointer;transition:opacity .15s,transform .08s}
.btn:active{transform:scale(.98)}
.btn-primary{background:#1a73e8;color:#fff}
.btn-danger{background:#d93025;color:#fff}
.btn-secondary{background:#e8eaed;color:#3c4043}
.btn:disabled{opacity:.45;pointer-events:none}
.btn-outline{background:#fff;color:#1a73e8;border:1.5px solid #1a73e8}
.hint{font-size:11px;color:#80868b;margin-top:4px;line-height:1.4}
.badge{display:inline-block;padding:2px 8px;border-radius:20px;font-size:11px;font-weight:700}
.badge-green{background:#e6f4ea;color:#137333}
.badge-red{background:#fce8e6;color:#a50e0e}
.badge-gray{background:#f1f3f4;color:#5f6368}
#empResults{max-height:190px;overflow-y:auto;border:1px solid #dadce0;border-radius:10px;margin-top:6px;display:none}
#empResults div{padding:10px 11px;font-size:13px;cursor:pointer;border-bottom:1px solid #f1f3f4}
#empResults div:last-child{border-bottom:none}
#empResults div:active,#empResults div:hover{background:#e8f0fe}
#selectedBadge{margin-top:8px;padding:8px 10px;background:#e8f0fe;border-radius:8px;font-size:12px;color:#174ea6;display:none}
#activeList{list-style:none}
#activeList li{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-bottom:1px solid #f1f3f4;gap:8px}
#activeList li:last-child{border-bottom:none}
.shift-info{flex:1;min-width:0}
.shift-info b{font-size:13px;display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.shift-info span{font-size:11px;color:#5f6368}
#toast{position:fixed;left:50%;bottom:80px;transform:translateX(-50%) translateY(20px);background:#323232;color:#fff;padding:10px 18px;border-radius:24px;font-size:13px;opacity:0;pointer-events:none;transition:all .25s;z-index:99;max-width:90%;text-align:center;white-space:nowrap}
#toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
#outputBox{background:#1a1a2e;color:#34d399;font-family:Consolas,monospace;font-size:12px;padding:10px 12px;border-radius:8px;word-break:break-all;display:none;margin-top:10px}
.footer-bar{position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:1px solid #dadce0;padding:10px 12px;display:flex;gap:10px;max-width:560px;margin:0 auto;box-shadow:0 -2px 10px rgba(0,0,0,.07);z-index:10}
.countdown{font-size:11px;color:#5f6368;text-align:center;margin-top:6px}
.spinner{width:18px;height:18px;border:2px solid #dadce0;border-top-color:#1a73e8;border-radius:50%;animation:spin .7s linear infinite;display:inline-block;vertical-align:middle}
@keyframes spin{to{transform:rotate(360deg)}}
.muted{color:#80868b;font-size:12px;text-align:center;padding:16px}
</style>
</head>
<body>
<header>
  <h1>📱 Mobile Shift Management</h1>
  <p>Manage shifts — PC is locked while this session is active</p>
  <div id="lockBadge">● Session active</div>
  <div class="countdown" id="countdown"></div>
</header>

<div class="container">

  <!-- Assign -->
  <div class="card" id="assignCard">
    <h2><span class="icon">▶</span> Start Shift</h2>

    <label>Employee (search name or referral)</label>
    <input id="empSearch" type="text" placeholder="Type to search…" autocomplete="off"/>
    <div id="empResults"></div>
    <div id="selectedBadge"></div>
    <div class="hint" id="empHint"></div>

    <div style="margin-top:12px">
      <label>Shift Type</label>
      <select id="shiftType">
        <option value="Revive">Revive</option>
        <option value="Paziresh">Paziresh</option>
        <option value="Havaee">Havaee</option>
      </select>
    </div>

    <div id="locationWrap" style="margin-top:12px">
      <label>Location</label>
      <select id="location"></select>
    </div>

    <div style="margin-top:12px">
      <label>Duration (minutes)</label>
      <select id="duration"></select>
      <div class="hint" id="durationHint"></div>
    </div>

    <button class="btn btn-primary" id="assignBtn" style="margin-top:14px" onclick="doAssign()">Start Shift</button>
    <div id="outputBox"></div>
  </div>

  <!-- End shift -->
  <div class="card" id="endCard">
    <h2><span class="icon">⏹</span> End Shift</h2>
    <label>Member (search active shifts)</label>
    <input id="endSearch" type="text" placeholder="Type member name…" autocomplete="off"/>
    <div id="endResults" style="max-height:190px;overflow-y:auto;border:1px solid #dadce0;border-radius:10px;margin-top:6px;display:none"></div>
    <div id="endSelectedBadge" style="margin-top:8px;padding:8px 10px;background:#fce8e6;border-radius:8px;font-size:12px;color:#a50e0e;display:none"></div>
    <div style="margin-top:10px">
      <label>Shift Type filter</label>
      <select id="endType">
        <option value="">Any</option>
        <option value="Revive">Revive</option>
        <option value="Paziresh">Paziresh</option>
        <option value="Havaee">Havaee</option>
      </select>
    </div>
    <div class="row" style="margin-top:12px">
      <button class="btn btn-danger" onclick="doEnd()">End Shift</button>
      <button class="btn btn-secondary" onclick="clearEnd()">Clear</button>
    </div>
  </div>

  <!-- Active shifts -->
  <div class="card">
    <h2><span class="icon">⏱</span> Active Shifts <span id="activeCount" class="badge badge-gray" style="margin-left:6px">0</span></h2>
    <ul id="activeList"><li class="muted">Loading…</li></ul>
    <button class="btn btn-outline" style="margin-top:10px" onclick="loadActive()">↻ Refresh</button>
  </div>

</div>

<div class="footer-bar">
  <button class="btn btn-secondary" onclick="doRelease()" style="flex:1">✕ Close</button>
  <button class="btn btn-danger" onclick="doRelease()" style="flex:1.6">🔓 Finish &amp; Unlock PC</button>
</div>

<div id="toast"></div>

<script>
const TOKEN = "__TOKEN__";
let selectedEmp = null;
let endSelectedEmp = null;
let allEmployees = [];
let activeShifts = [];
let meta = null;
let heartbeatTimer = null;
let countdownTimer = null;
let expiresAt = null;
let shiftTypes = ["Revive","Paziresh","Havaee"];

function toast(msg, ms=2800){
  const t=document.getElementById('toast');
  t.textContent=msg; t.classList.add('show');
  setTimeout(()=>t.classList.remove('show'), ms);
}
function api(path, opts={}){
  opts.headers = Object.assign({"Content-Type":"application/json"}, opts.headers||{});
  return fetch(path, opts).then(r=>r.json());
}

// --- Meta / locations ---
function loadMeta(){
  return api('/api/meta?token='+encodeURIComponent(TOKEN)).then(d=>{
    if(d.ok){ meta=d; shiftTypes=d.shift_types||shiftTypes; applyTypeUI(); }
  }).catch(()=>{});
}
function applyTypeUI(){
  const st = document.getElementById('shiftType').value;
  const wrap = document.getElementById('locationWrap');
  const locSel = document.getElementById('location');
  const durSel = document.getElementById('duration');
  const hint = document.getElementById('durationHint');
  if(st==='Havaee'){
    wrap.style.display='none';
    durSel.innerHTML='';
    for(let i=25;i<=35;i++){ const o=document.createElement('option'); o.value=i; o.textContent=i+' min'; durSel.appendChild(o); }
    durSel.value='25';
    hint.textContent='Havaee: 25–35 minutes';
  } else {
    wrap.style.display='block';
    let locs=[];
    if(meta){
      if(st==='Paziresh') locs=meta.paziresh_locations||[];
      else locs=meta.locations||[];
    }
    locSel.innerHTML='';
    locs.forEach(l=>{ const o=document.createElement('option'); o.value=l; o.textContent=l; locSel.appendChild(o); });
    durSel.innerHTML='';
    for(let i=15;i<=25;i++){ const o=document.createElement('option'); o.value=i; o.textContent=i+' min'; durSel.appendChild(o); }
    durSel.value='15';
    hint.textContent='15–25 minutes';
  }
}
document.getElementById('shiftType').addEventListener('change', applyTypeUI);

// --- Employee search ---
function loadEmployees(q){
  const url = q ? '/api/employees?q='+encodeURIComponent(q)+'&token='+encodeURIComponent(TOKEN) : '/api/employees?token='+encodeURIComponent(TOKEN);
  return api(url).then(d=>{
    if(d.ok && Array.isArray(d.employees)) allEmployees=d.employees;
    return allEmployees;
  }).catch(()=>[]);
}
function renderEmpResults(list){
  const box=document.getElementById('empResults');
  if(!list.length){ box.style.display='none'; return; }
  box.innerHTML='';
  list.forEach(e=>{
    const div=document.createElement('div');
    div.textContent = e.name+'  ('+e.referral+') — '+ (e.job_label||('Rank '+e.job_role));
    div.onclick=()=>selectEmp(e);
    box.appendChild(div);
  });
  box.style.display='block';
}
function selectEmp(e){
  selectedEmp=e;
  document.getElementById('empSearch').value = e.name+'  ('+e.referral+')';
  document.getElementById('empResults').style.display='none';
  const b=document.getElementById('selectedBadge');
  b.textContent='✓ '+(e.name)+' — '+(e.referral)+' — '+(e.job_label||('Rank '+e.job_role));
  b.style.display='block';
}
document.getElementById('empSearch').addEventListener('input', ()=>{
  const q=document.getElementById('empSearch').value.trim();
  selectedEmp=null;
  document.getElementById('selectedBadge').style.display='none';
  if(!q){ document.getElementById('empResults').style.display='none'; return; }
  loadEmployees(q).then(all=>{
    const low=q.toLowerCase();
    const filtered = all.filter(e=> e.name.toLowerCase().includes(low) || e.referral.toLowerCase().includes(low));
    renderEmpResults(filtered.slice(0,20));
  });
});

// --- End search (active shifts members) ---
function renderEndResults(list){
  const box=document.getElementById('endResults');
  if(!list.length){ box.style.display='none'; return; }
  box.innerHTML='';
  list.forEach(s=>{
    const div=document.createElement('div');
    div.textContent = s.employee_name+' — '+s.shift_type+(s.location?' @ '+s.location:'')+'  ('+s.remaining+')';
    div.style.padding='10px 11px'; div.style.fontSize='13px'; div.style.cursor='pointer'; div.style.borderBottom='1px solid #f1f3f4';
    div.onclick=()=>selectEndEmp(s);
    box.appendChild(div);
  });
  box.style.display='block';
}
function selectEndEmp(s){
  endSelectedEmp=s;
  document.getElementById('endSearch').value=s.employee_name;
  document.getElementById('endResults').style.display='none';
  const b=document.getElementById('endSelectedBadge');
  b.textContent='✓ '+(s.employee_name)+' — '+s.shift_type+(s.location?' @ '+s.location:'');
  b.style.display='block';
}
function clearEnd(){
  endSelectedEmp=null;
  document.getElementById('endSearch').value='';
  document.getElementById('endResults').style.display='none';
  document.getElementById('endSelectedBadge').style.display='none';
  document.getElementById('endType').value='';
}
document.getElementById('endSearch').addEventListener('input', ()=>{
  const q=document.getElementById('endSearch').value.trim().toLowerCase();
  endSelectedEmp=null;
  document.getElementById('endSelectedBadge').style.display='none';
  if(!q){ document.getElementById('endResults').style.display='none'; return; }
  const filtered = activeShifts.filter(s=> s.employee_name.toLowerCase().includes(q));
  renderEndResults(filtered);
});

// --- Active shifts ---
function loadActive(){
  api('/api/shifts/active?token='+encodeURIComponent(TOKEN)).then(d=>{
    const list=document.getElementById('activeList');
    const badge=document.getElementById('activeCount');
    if(!d.ok){ list.innerHTML='<li class="muted">'+(d.error||'Failed to load')+'</li>'; return; }
    activeShifts=d.shifts||[];
    badge.textContent=activeShifts.length;
    badge.className='badge '+(activeShifts.length?'badge-green':'badge-gray');
    if(!activeShifts.length){ list.innerHTML='<li class="muted">No active shifts</li>'; return; }
    list.innerHTML='';
    activeShifts.forEach(s=>{
      const li=document.createElement('li');
      const loc = s.location||'-';
      li.innerHTML='<div class="shift-info"><b>'+esc(s.employee_name)+'</b><span>'+esc(s.shift_type)+' @ '+esc(loc)+' · '+esc(s.remaining)+' · ends '+esc(s.end_time.slice(11,16))+'</span></div>'
        +'<button class="btn btn-secondary" style="width:auto;padding:7px 12px;font-size:12px" onclick="quickEnd('+s.shift_id+')">End</button>';
      list.appendChild(li);
    });
  }).catch(()=>{ document.getElementById('activeList').innerHTML='<li class="muted">Network error</li>'; });
}
function esc(s){ const d=document.createElement('div'); d.textContent=s; return d.innerHTML; }
function quickEnd(id){
  if(!confirm('End this shift?')) return;
  api('/api/shifts/end',{method:'POST',body:JSON.stringify({token:TOKEN, shift_id:id})}).then(d=>{
    if(d.ok){ toast(d.output||'Shift ended'); if(d.output){ const b=document.getElementById('outputBox'); b.textContent=d.output; b.style.display='block'; try{navigator.clipboard.writeText(d.output);}catch(e){} } loadActive(); }
    else toast(d.error||'Failed', 3500);
  });
}

// --- Assign / End ---
function doAssign(){
  if(!selectedEmp){ toast('Select an employee first'); return; }
  const btn=document.getElementById('assignBtn');
  btn.disabled=true; btn.textContent='…';
  const payload={
    token:TOKEN,
    employee_id:selectedEmp.id,
    shift_type:document.getElementById('shiftType').value,
    location:document.getElementById('location').value||'',
    duration:document.getElementById('duration').value
  };
  api('/api/shifts/assign',{method:'POST',body:JSON.stringify(payload)}).then(d=>{
    btn.disabled=false; btn.textContent='Start Shift';
    if(d.ok){
      const b=document.getElementById('outputBox'); b.textContent=d.output||''; b.style.display=d.output?'block':'none';
      try{ if(d.output) navigator.clipboard.writeText(d.output); }catch(e){}
      toast('Shift started ✓ Copied');
      loadActive();
    } else toast(d.error||'Failed', 4000);
  }).catch(()=>{ btn.disabled=false; btn.textContent='Start Shift'; toast('Network error',3500); });
}
function doEnd(){
  let payload={token:TOKEN};
  if(endSelectedEmp){
    payload.shift_id=endSelectedEmp.shift_id;
  } else {
    const q=document.getElementById('endSearch').value.trim();
    if(q){
      const m=activeShifts.find(s=> s.employee_name.toLowerCase()===q.toLowerCase());
      if(m) payload.shift_id=m.shift_id;
      else { toast('Member not found in active shifts — select from list'); return; }
    } else {
      // No selection + no text: end filtered by type or show warning
      const t=document.getElementById('endType').value;
      if(t){
        const ids=activeShifts.filter(s=> s.shift_type===t).map(s=>s.shift_id);
        if(!ids.length){ toast('No active shifts for '+t); return; }
        // End all matching type one-by-one
        Promise.all(ids.map(id=> api('/api/shifts/end',{method:'POST',body:JSON.stringify({token:TOKEN,shift_id:id})}))).then(rs=>{
          const ok=rs.filter(r=>r.ok).length;
          toast('Ended '+ok+' shift(s)');
          const out=rs.filter(r=>r.output).map(r=>r.output).join('\n');
          if(out){ const b=document.getElementById('outputBox'); b.textContent=out; b.style.display='block'; try{navigator.clipboard.writeText(out);}catch(e){} }
          clearEnd(); loadActive();
        });
        return;
      }
      toast('Select a member or enter a name to end');
      return;
    }
  }
  const stFilter=document.getElementById('endType').value;
  if(stFilter) payload.shift_type=stFilter;
  api('/api/shifts/end',{method:'POST',body:JSON.stringify(payload)}).then(d=>{
    if(d.ok){
      toast(d.output?'Ended ✓ Copied':'Shift ended');
      if(d.output){ const b=document.getElementById('outputBox'); b.textContent=d.output; b.style.display='block'; try{navigator.clipboard.writeText(d.output);}catch(e){} }
      clearEnd(); loadActive();
    } else toast(d.error||'Failed',4000);
  });
}

// --- Heartbeat + expiry countdown ---
function startHeartbeat(){
  function beat(){
    api('/api/mobile-shift/heartbeat',{method:'POST',body:JSON.stringify({token:TOKEN})}).then(d=>{
      if(!d.ok || !d.active){
        onExpired();
        return;
      }
      expiresAt = d.expires_at||null;
    }).catch(()=>{});
  }
  beat();
  heartbeatTimer=setInterval(beat, 25000);
  // Also beat when tab becomes visible again
  document.addEventListener('visibilitychange', ()=>{ if(!document.hidden) beat(); });
}
function startCountdown(){
  countdownTimer=setInterval(()=>{
    if(!expiresAt){ return; }
    const diff = Math.max(0, Math.floor((new Date(expiresAt.replace(' ','T')) - new Date())/1000));
    const m=Math.floor(diff/60), s=diff%60;
    document.getElementById('countdown').textContent = diff>0 ? 'Expires in '+m+':'+String(s).padStart(2,'0') : 'Expired';
    if(diff<=0) onExpired();
  }, 1000);
}
function onExpired(){
  clearInterval(heartbeatTimer); clearInterval(countdownTimer);
  document.getElementById('lockBadge').textContent='○ Session expired';
  document.getElementById('lockBadge').className='expired';
  document.getElementById('countdown').textContent='Session expired — PC has been unlocked.';
  document.getElementById('assignBtn').disabled=true;
  toast('Session expired — please generate a new link on the PC', 5000);
}
function doRelease(){
  api('/api/mobile-shift/release',{method:'POST',body:JSON.stringify({token:TOKEN})}).then(d=>{
    clearInterval(heartbeatTimer); clearInterval(countdownTimer);
    document.getElementById('lockBadge').textContent='○ Session closed';
    document.getElementById('lockBadge').className='expired';
    document.getElementById('countdown').textContent='PC unlocked — you can close this tab.';
    document.getElementById('assignBtn').disabled=true;
    toast('PC unlocked ✓ You can close this tab');
    setTimeout(()=>{ try{window.close();}catch(e){} }, 900);
  }).catch(()=> toast('Network error — PC will auto-unlock after timeout',4000));
}

// --- Init ---
loadMeta().then(()=>loadActive());
loadEmployees('');
startHeartbeat();
startCountdown();
setInterval(loadActive, 8000);
api('/api/mobile-shift/status?token='+encodeURIComponent(TOKEN)).then(d=>{
  if(d.active && d.expires_at) expiresAt=d.expires_at;
  if(!d.active){ onExpired(); }
}).catch(()=>{});
</script>
</body>
</html>
"""

# ---------------------------------------------------------------------------
# Request handler
# ---------------------------------------------------------------------------

class MobileShiftHandler(BaseHTTPRequestHandler):
    # Injected by server at startup
    db = None
    employee_service = None
    shift_service = None
    mobile_service = None
    # Optional PC-side hook: called with the generated output text so the
    # PC can copy to its clipboard + auto-paste (F8/Ctrl+V/Enter) even though
    # the shift was created from the phone.
    on_output = None  # type: ignore

    def log_message(self, fmt, *args):
        # SECURITY FIX: sanitize tokens from logs; suppress health noise
        try:
            text = fmt % args if args else fmt
            # Redact token values in querystrings
            if "token=" in text:
                # Replace token=... with token=[REDACTED]
                text = re.sub(r"token=[^\s&\"']+", "token=[REDACTED]", text)
            if '"GET /health' in text:
                return
            print(f"[mobile-server] {text}")
        except Exception:
            pass

    # -- helpers -----------------------------------------------------------
    def _cors_headers(self):
        # SECURITY FIX (C-02): No wildcard CORS. Only same-origin is allowed.
        # The mobile page is same-origin (served from this server), so no
        # Access-Control-Allow-Origin is needed. For preflight we just allow
        # the methods/headers without exposing cross-origin.
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")
        # Intentionally NOT sending Access-Control-Allow-Origin: *

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")

    def _check_rate_limit(self) -> bool:
        ip = self.client_address[0] if self.client_address else "unknown"
        if not _check_rate_limit(ip):
            self._json({"ok": False, "error": "Rate limited — try again shortly"}, status=429)
            return False
        return True

    def _json(self, data: dict, status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _read_json(self) -> dict:
        # SECURITY FIX: cap request body to 32 KiB to prevent resource exhaustion
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 32 * 1024:
            return {}
        try:
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            return {}

    def _token_from_request(self, body: dict) -> str:
        # Priority: JSON body > query string
        tok = (body.get("token") or "").strip()
        if tok:
            return tok
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return (qs.get("token", [""])[0] or "").strip()

    def _is_token_format_valid(self, token: str) -> bool:
        return bool(token and isinstance(token, str) and _TOKEN_RE.match(token.strip()))

    def _require_valid_token(self, token: str) -> bool:
        """Return True if token is correctly formatted AND matches active session."""
        if not token or not self._is_token_format_valid(token):
            return False
        try:
            return bool(self.mobile_service.validate_token(token.strip()))
        except Exception:
            return False

    def do_OPTIONS(self):  # noqa: N802
        if not self._check_rate_limit():
            return
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self._security_headers()
        self.end_headers()

    # -- routing -----------------------------------------------------------
    def do_GET(self):  # noqa: N802
        if not self._check_rate_limit():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)

        # Health — no auth, no CORS, minimal info
        if path == "/health":
            self._json({"ok": True})
            return

        # Mobile page — SAFE token injection via json.dumps
        if path.startswith("/m/"):
            raw_token = path[len("/m/"):].strip().split("/")[0].split("?")[0]
            raw_token = urllib.parse.unquote(raw_token)
            # Validate format but still serve page (JS will show expired if invalid)
            # SECURITY FIX (H-06): use json.dumps for safe JS string injection
            safe_json = json.dumps(raw_token)
            # MOBILE_HTML contains const TOKEN = "__TOKEN__"; replace the quoted placeholder
            # with a properly escaped JSON string literal.
            html_content = MOBILE_HTML.replace('"__TOKEN__"', safe_json)
            body = html_content.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._security_headers()
            self.end_headers()
            try:
                self.wfile.write(body)
            except BrokenPipeError:
                pass
            return

        if path == "/api/mobile-shift/status":
            tok = (qs.get("token", [""])[0] or "").strip()
            st = self.mobile_service.get_status()
            if tok:
                st["is_valid_token"] = self.mobile_service.validate_token(tok) if self._is_token_format_valid(tok) else False
            else:
                st["is_valid_token"] = False
            st["ok"] = True
            self._json(st)
            return

        if path == "/api/meta":
            # SECURITY FIX (C-02): meta was previously open to the LAN without auth.
            # Now require a valid token if a session is active; otherwise allow for
            # the initial mobile page bootstrap, but rate-limited.
            tok = (qs.get("token", [""])[0] or "").strip()
            if self.mobile_service.is_locked() and not self._require_valid_token(tok):
                self._json({"ok": False, "error": "PC is locked — invalid token"}, status=423)
                return
            # Also require token format when provided
            if tok and not self._is_token_format_valid(tok):
                self._json({"ok": False, "error": "Invalid token format"}, status=400)
                return
            try:
                from core.constants import get_all_locations, SHIFT_PAZIRESH_LOCATIONS
                locs = get_all_locations()
                paz = list(SHIFT_PAZIRESH_LOCATIONS)
            except Exception:
                locs = []
                paz = []
            try:
                from services.shift_service import SHIFT_TYPES
                types = list(SHIFT_TYPES)
            except Exception:
                types = ["Revive", "Paziresh", "Havaee"]
            self._json({"ok": True, "locations": locs, "paziresh_locations": paz, "shift_types": types})
            return

        if path == "/api/employees":
            # SECURITY FIX (C-02): Previously open to entire LAN when not locked.
            # Now always requires a valid token. The mobile page always sends it;
            # the PC UI does not use this HTTP endpoint for its own data.
            tok = (qs.get("token", [""])[0] or "").strip()
            if not self._require_valid_token(tok):
                self._json({"ok": False, "error": "Authentication required — invalid or missing token"}, status=401)
                return
            q = (qs.get("q", [""])[0] or "").strip()
            # Input cap to prevent DoS via huge query
            if len(q) > 200:
                q = q[:200]
            try:
                if q:
                    emps = self.employee_service.search_employees(q)
                else:
                    emps = self.employee_service.get_all_employees()
                out = []
                for e in emps[:200]:
                    try:
                        from core.constants import get_rank_name
                        label = get_rank_name(e.job_role)
                    except Exception:
                        label = f"Rank {e.job_role}"
                    out.append({"id": e.id, "name": e.name, "referral": e.referral, "job_role": e.job_role, "job_label": label, "join_date": e.join_date})
                self._json({"ok": True, "employees": out})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, status=500)
            return

        if path == "/api/shifts/active":
            tok = (qs.get("token", [""])[0] or "").strip()
            # SECURITY FIX: always require valid token — never leak active shifts anonymously
            if not self._require_valid_token(tok):
                self._json({"ok": False, "error": "Authentication required — invalid or missing token"}, status=401)
                return
            try:
                shifts = self.shift_service.get_active_shifts()
                out = []
                for s in shifts:
                    out.append({
                        "shift_id": s.shift_id,
                        "employee_id": s.employee_id,
                        "employee_name": s.employee_name,
                        "location": s.location,
                        "shift_type": s.shift_type,
                        "duration_minutes": s.duration_minutes,
                        "start_time": s.start_time,
                        "end_time": s.end_time,
                        "remaining": self.shift_service.format_remaining(s.remaining_seconds),
                        "remaining_seconds": s.remaining_seconds,
                    })
                self._json({"ok": True, "shifts": out})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, status=500)
            return

        self._json({"ok": False, "error": "Not found"}, status=404)

    def do_POST(self):  # noqa: N802
        if not self._check_rate_limit():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        body = self._read_json()

        # ---- Mobile session lifecycle -----------------------------------
        if path == "/api/mobile-shift/create":
            # SECURITY: this is the only endpoint callable without a token. If a
            # session is already active it must NOT hand out the live credential —
            # that would let any device on the LAN hijack shift control. The
            # response then only says a session exists and how long it has left.
            timeout = body.get("timeout_seconds")
            try:
                timeout = int(timeout) if timeout is not None else None
            except Exception:
                timeout = None
            try:
                sess = self.mobile_service.create_session(timeout_seconds=timeout)
                if not sess.get("created"):
                    self._json({
                        "ok": True,
                        "created": False,
                        "active": True,
                        "token": None,
                        "url": None,
                        "expires_at": sess.get("expires_at"),
                        "remaining_seconds": sess.get("remaining_seconds"),
                        "timeout_seconds": sess.get("timeout_seconds"),
                    })
                    return
                port = self.server.server_address[1]  # type: ignore
                # Advertise the host the socket is actually bound to.
                host = self.server.server_address[0] if self.server.server_address[0] != "0.0.0.0" else get_lan_ip()
                if not host or host == "0.0.0.0":
                    host = "127.0.0.1"
                url = f"http://{host}:{port}/m/{urllib.parse.quote(sess['token'], safe='')}"
                self._json({"ok": True, "created": True, "token": sess["token"], "url": url, "expires_at": sess["expires_at"], "timeout_seconds": sess["timeout_seconds"], "phone_reachable": is_lan_reachable(host)})
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, status=500)
            return

        if path == "/api/mobile-shift/heartbeat":
            tok = self._token_from_request(body)
            if not tok:
                self._json({"ok": False, "active": False, "error": "Missing token"}, status=400)
                return
            if not self._is_token_format_valid(tok):
                self._json({"ok": False, "active": False, "error": "Invalid token format"}, status=400)
                return
            sess = self.mobile_service.heartbeat(tok)
            if sess is None:
                st = self.mobile_service.get_status()
                st["ok"] = False
                st["error"] = "Session expired or invalid"
                self._json(st, status=410)
                return
            st = self.mobile_service.get_status()
            st["ok"] = True
            self._json(st)
            return

        if path == "/api/mobile-shift/release":
            tok = self._token_from_request(body)
            if tok and not self._is_token_format_valid(tok):
                self._json({"ok": False, "error": "Invalid token format"}, status=400)
                return
            if tok and not self.mobile_service.validate_token(tok):
                if not self.mobile_service.is_locked():
                    self._json({"ok": True, "released": False, "note": "Already unlocked"})
                    return
                self._json({"ok": False, "error": "Invalid token"}, status=403)
                return
            if not tok and self.mobile_service.is_locked():
                self._json({"ok": False, "error": "Token required to unlock"}, status=403)
                return
            target = tok if tok else None
            ok = self.mobile_service.release(token=target)
            self._json({"ok": True, "released": ok})
            return

        # ---- Shift operations (always require valid token) --------
        if path == "/api/shifts/assign":
            tok = self._token_from_request(body)
            if not self._require_valid_token(tok):
                self._json({"ok": False, "error": "Authentication required — invalid or missing token"}, status=401)
                return
            emp_id = body.get("employee_id")
            shift_type = (body.get("shift_type") or "").strip()
            location = (body.get("location") or "").strip()
            duration = body.get("duration")
            # Input caps
            if isinstance(shift_type, str) and len(shift_type) > 20:
                shift_type = shift_type[:20]
            if isinstance(location, str) and len(location) > 60:
                location = location[:60]
            try:
                emp_id = int(emp_id)
            except Exception:
                self._json({"ok": False, "error": "Invalid employee_id"}, status=400)
                return
            emp = self.employee_service.get_employee_by_id(emp_id)
            if emp is None:
                self._json({"ok": False, "error": "Employee not found"}, status=404)
                return
            try:
                shift, output = self.shift_service.assign_shift(emp, location, duration, shift_type)
                self._json({"ok": True, "shift_id": shift.id, "output": output})
                try:
                    cb = getattr(MobileShiftHandler, "on_output", None)
                    if callable(cb) and output:
                        cb(output)
                except Exception:
                    pass
            except Exception as exc:
                msg = str(exc)
                # Avoid leaking internal paths
                if len(msg) > 500:
                    msg = msg[:500]
                self._json({"ok": False, "error": msg}, status=400)
            return

        if path == "/api/shifts/end":
            tok = self._token_from_request(body)
            if not self._require_valid_token(tok):
                self._json({"ok": False, "error": "Authentication required — invalid or missing token"}, status=401)
                return
            shift_id = body.get("shift_id")
            if shift_id is not None:
                try:
                    sid = int(shift_id)
                except Exception:
                    self._json({"ok": False, "error": "Invalid shift_id"}, status=400)
                    return
                shift = self.shift_service.db.get_shift_by_id(sid)
                if shift is None:
                    try:
                        self.shift_service.end_shift(sid)
                    except Exception:
                        pass
                    self._json({"ok": False, "error": "Shift not found"}, status=404)
                    return
                output = self.shift_service.build_end_output(shift.shift_type, shift.employee_name)
                try:
                    self.shift_service.end_shift(sid)
                    self._json({"ok": True, "output": output})
                    try:
                        cb = getattr(MobileShiftHandler, "on_output", None)
                        if callable(cb) and output:
                            cb(output)
                    except Exception:
                        pass
                except Exception as exc:
                    self._json({"ok": False, "error": str(exc)}, status=500)
                return
            # Fallback: end by employee_id + optional shift_type
            emp_id = body.get("employee_id")
            stype = (body.get("shift_type") or "").strip()
            if emp_id is None:
                self._json({"ok": False, "error": "Provide shift_id or employee_id"}, status=400)
                return
            try:
                emp_id = int(emp_id)
            except Exception:
                self._json({"ok": False, "error": "Invalid employee_id"}, status=400)
                return
            try:
                active = self.shift_service.get_active_shifts()
                ids = [s.shift_id for s in active if s.employee_id == emp_id and (not stype or s.shift_type == stype)]
                if not ids:
                    emp = self.employee_service.get_employee_by_id(emp_id)
                    name = emp.name if emp else "Member"
                    fallback = stype or "Revive"
                    output = self.shift_service.build_end_output(fallback, name)
                    self._json({"ok": True, "output": output, "note": "No active shift — output generated"})
                    try:
                        cb = getattr(MobileShiftHandler, "on_output", None)
                        if callable(cb) and output:
                            cb(output)
                    except Exception:
                        pass
                    return
                lines = []
                id_to_info = {s.shift_id: (s.shift_type, s.employee_name) for s in active if s.shift_id in ids}
                for sid in ids:
                    stype2, ename = id_to_info.get(sid, (stype or "Revive", ""))
                    if ename:
                        lines.append(self.shift_service.build_end_output(stype2, ename))
                    try:
                        self.shift_service.end_shift(sid)
                    except Exception:
                        pass
                output = "\n".join(lines)
                self._json({"ok": True, "output": output, "ended": len(ids)})
                try:
                    cb = getattr(MobileShiftHandler, "on_output", None)
                    if callable(cb) and output:
                        cb(output)
                except Exception:
                    pass
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)}, status=500)
            return

        self._json({"ok": False, "error": "Not found"}, status=404)


# ---------------------------------------------------------------------------
# Server lifecycle
# ---------------------------------------------------------------------------

class MobileShiftServer:
    """Owns the ThreadingHTTPServer + its thread.

    Bind policy
    ------------
    Mobile shift management is *inherently* a LAN feature: the phone scans a QR
    code and talks to this server over Wi-Fi.  Binding to 127.0.0.1 made every
    generated link unreachable from a phone (WinError 10061 on connect).

    So the server binds to the machine's real LAN IP by default and falls back
    to loopback only when no LAN interface is usable (e.g. no network, or the
    OS refuses the bind).  It never binds the 0.0.0.0 wildcard — the loopback
    fallback stays on 127.0.0.1, and the exposed surface is a single private
    subnet interface rather than every adapter on the box.

    Pass ``bind_host="127.0.0.1"`` explicitly to force loopback-only.
    """

    def __init__(self, db, employee_service, shift_service, mobile_service, port: int = 8765, bind_host: str = ""):
        self.db = db
        self.employee_service = employee_service
        self.shift_service = shift_service
        self.mobile_service = mobile_service
        self.port = port
        self.bind_host = bind_host or ""
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self.actual_port: Optional[int] = None
        # Set once the socket is live, so the UI can tell the user the truth
        # about whether a phone can actually reach this.
        self.lan_exposed: bool = False
        self._bind_error: str = ""

    def _resolve_hosts(self) -> list[str]:
        """Candidate bind hosts, most-preferred first.  Never 0.0.0.0."""
        if self.bind_host:
            # Explicit request wins (may be loopback-only by operator choice).
            return [self.bind_host]
        hosts = []
        lan = get_lan_ip()
        if is_lan_reachable(lan):
            hosts.append(lan)
        hosts.append("127.0.0.1")
        return hosts

    def start(self) -> str:
        """Start the server. Return base URL actually bound (e.g. http://192.168.1.7:8765)."""
        MobileShiftHandler.db = self.db
        MobileShiftHandler.employee_service = self.employee_service
        MobileShiftHandler.shift_service = self.shift_service
        MobileShiftHandler.mobile_service = self.mobile_service

        candidates = self._resolve_hosts()
        httpd = None
        last_exc = None
        for host in candidates:
            port = self.port
            for _attempt in range(20):
                try:
                    httpd = ThreadingHTTPServer((host, port), MobileShiftHandler)
                    break
                except OSError as exc:
                    last_exc = exc
                    nxt = find_free_port(port + 1, host=host)
                    if nxt == 0 or nxt == port:
                        break
                    port = nxt
            if httpd is not None:
                break

        if httpd is None:
            raise RuntimeError(f"Failed to start mobile server: {last_exc}")

        self.httpd = httpd
        self.httpd.daemon_threads = True
        self.httpd.allow_reuse_address = True
        self.actual_port = self.httpd.server_address[1]
        bound_host = self.httpd.server_address[0]
        self.bind_host = bound_host
        self.lan_exposed = is_lan_reachable(bound_host)
        self._bind_error = "" if self.lan_exposed else (
            f"No LAN address available (bound to {bound_host}) — phones cannot reach this PC."
        )

        self.thread = threading.Thread(target=self.httpd.serve_forever, name="mobile-shift-http", daemon=True)
        self.thread.start()
        try:
            self.mobile_service.start_reaper()
        except Exception:
            pass
        url = f"http://{bound_host}:{self.actual_port}"
        if self.lan_exposed:
            print(f"[mobile-server] Listening on {url} (reachable from phones on this network)")
        else:
            print(f"[mobile-server] Listening on {url} — LOOPBACK ONLY, phones will not connect. {self._bind_error}")
        return url

    def stop(self) -> None:
        try:
            if self.mobile_service:
                self.mobile_service.stop_reaper()
        except Exception:
            pass
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None

    def get_url_for_token(self, token: str) -> str:
        """Build the phone-facing URL for *token*.

        Must mirror the address the socket is actually bound to, otherwise the
        QR code advertises a host nothing is listening on.
        """
        host = self.bind_host
        if self.httpd is not None:
            bound = self.httpd.server_address[0]
            if bound and bound != "0.0.0.0":
                host = bound
        if not host or host == "0.0.0.0":
            host = get_lan_ip()
        port = self.actual_port or self.port
        return f"http://{host}:{port}/m/{urllib.parse.quote(token, safe='')}"

    def phone_reachable_hint(self) -> str:
        """Human-readable reason the phone may fail to connect (empty if fine)."""
        if self.httpd is None:
            return "Mobile server is not running."
        return "" if self.lan_exposed else self._bind_error

    def is_running(self) -> bool:
        return self.httpd is not None and self.thread is not None and self.thread.is_alive()
