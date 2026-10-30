from __future__ import annotations


DASHBOARD_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GhostOps Control Plane</title>
<style>
body{font-family:Inter,Segoe UI,sans-serif;background:#0b1020;color:#edf2ff;margin:0}main{max-width:1100px;margin:auto;padding:32px}
h1{margin:0 0 6px}.sub{color:#9ba9c7}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin:28px 0}
.card,.panel{background:#151d33;border:1px solid #283450;border-radius:14px;padding:18px}.value{font-size:30px;font-weight:700;color:#78e4c4}
input,button{padding:11px;border-radius:8px;border:1px solid #3a4868;background:#0f172a;color:white}button{cursor:pointer;background:#3158d4}
table{width:100%;border-collapse:collapse;margin-top:14px;font-size:13px}th,td{text-align:left;border-bottom:1px solid #283450;padding:9px}.critical{color:#ff8f9b}.high{color:#ffd479}
</style></head><body><main><h1>GhostOps Control Plane</h1><div class="sub">Operator-aware privacy remediation with independent verification</div>
<div class="panel"><label>Read token (only required when server RBAC is configured) <input id="token" type="password"></label> <button onclick="init();loadCase()">Connect</button></div>
<div class="cards" id="cards"></div><div class="panel"><label>Case ID <input id="caseId" value="case_100"></label> <button onclick="loadCase()">Inspect</button><div id="case"></div></div>
<script>
function headers(){let t=document.querySelector('#token').value;return t?{'Authorization':'Bearer '+t}:{}}
async function init(){let d=await(await fetch('/api/summary',{headers:headers()})).json();let s=d.plan||{};let w=d.workflow||{};let values=[['Cases',s.case_count||0],['Operational steps',s.operational_step_count||0],['Human approvals',s.human_approval_case_count||0],['Critical controls',(s.priority_counts||{}).CRITICAL||0],['Verified',w.VERIFIED||0]];document.querySelector('#cards').innerHTML=values.map(x=>`<div class="card"><div class="sub">${x[0]}</div><div class="value">${x[1]}</div></div>`).join('')}
async function loadCase(){let id=document.querySelector('#caseId').value;let d=await(await fetch('/api/case?case_id='+encodeURIComponent(id),{headers:headers()})).json();let c=d.operator_plan;if(!c){document.querySelector('#case').textContent=d.error||'Case not found';return}let state=Object.fromEntries((d.workflow||[]).map(x=>[x.step_no,x.status]));document.querySelector('#case').innerHTML=`<h3>${c.case_id} · risk ${c.risk_score}</h3><table><tr><th>#</th><th>Phase</th><th>Operation</th><th>Executor</th><th>Verifier</th><th>Priority</th><th>State</th></tr>${c.operational_steps.map(x=>`<tr><td>${x.step_no}</td><td>${x.phase}</td><td>${x.operation}</td><td>${x.execution_operator}</td><td>${x.verification_operator}</td><td class="${x.priority.toLowerCase()}">${x.priority}</td><td>${state[x.step_no]||'NOT INITIALIZED'}</td></tr>`).join('')}</table>`}
init();loadCase();
</script></main></body></html>"""
