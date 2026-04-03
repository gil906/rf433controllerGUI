"use strict";
let ws=null,wsRetry=0,gpioAvailable=false,backendName="mock",settings={},blindsList=[],customSignals=[];
let historyPage=0,feedCount=0,learnTarget=null,isRecording=false,recordedSignals=[];
let sniffActive=false,sniffPoll=null;
const HIST_SIZE=50,MAX_PTS=80,rxBuf=[],txBuf=[],edgeBuf=[];
let timelineChart,rxChart,txChart,edgeChart,protocolChart,topcodesChart;
let lastEdgeCount=0,audioCtx=null;
let blindStates={},groupsList=[],schedulesList=[];
let historyData=[];
let currentTabIdx=0;

const ax={grid:{color:"#272a3a"},ticks:{color:"#6c7086",maxTicksLimit:8}};
const TAB_ORDER=["dashboard","blinds","groups","schedules","receiver","transmitter","signals","recordings","history","diagnostics","settings"];

// ── Animated counter ─────────────────────────────────────────
function animateCounter(el,newVal){
  const old=parseInt(el.textContent)||0;
  if(old===newVal)return;
  el.textContent=newVal;
  el.classList.add("bump");
  setTimeout(()=>el.classList.remove("bump"),150);
}

// ── Ripple effect ────────────────────────────────────────────
document.addEventListener("click",e=>{
  const btn=e.target.closest(".ripple,.btn");
  if(!btn)return;
  const rect=btn.getBoundingClientRect();
  const circle=document.createElement("span");
  const size=Math.max(rect.width,rect.height);
  circle.style.width=circle.style.height=size+"px";
  circle.style.left=(e.clientX-rect.left-size/2)+"px";
  circle.style.top=(e.clientY-rect.top-size/2)+"px";
  circle.className="ripple-circle";
  btn.style.position="relative";btn.style.overflow="hidden";
  btn.appendChild(circle);
  setTimeout(()=>circle.remove(),500);
});

function initCharts(){
  const b={responsive:true,animation:{duration:200},plugins:{legend:{labels:{color:"#9399b2",font:{size:11}}}}};
  timelineChart=new Chart(document.getElementById("timeline-chart"),{type:"line",data:{labels:[],datasets:[
    {label:"RX",data:[],borderColor:"#a6e3a1",backgroundColor:"rgba(166,227,161,.12)",pointRadius:3,tension:.3,fill:true},
    {label:"TX",data:[],borderColor:"#89b4fa",backgroundColor:"rgba(137,180,250,.12)",pointRadius:3,tension:.3,fill:true}
  ]},options:{...b,scales:{x:ax,y:{...ax,title:{display:true,text:"Code",color:"#6c7086"}}}}});

  rxChart=new Chart(document.getElementById("rx-chart"),{type:"scatter",
    data:{datasets:[{label:"Received",data:[],backgroundColor:"#a6e3a1",pointRadius:5}]},
    options:{...b,scales:{x:{type:"linear",title:{display:true,text:"Time (s)",color:"#6c7086"},...ax},y:{title:{display:true,text:"Code",color:"#6c7086"},...ax}}}});

  txChart=new Chart(document.getElementById("tx-chart"),{type:"scatter",
    data:{datasets:[{label:"Transmitted",data:[],backgroundColor:"#89b4fa",pointRadius:5}]},
    options:{...b,scales:{x:{type:"linear",title:{display:true,text:"Time (s)",color:"#6c7086"},...ax},y:{title:{display:true,text:"Code",color:"#6c7086"},...ax}}}});

  edgeChart=new Chart(document.getElementById("edge-chart"),{type:"line",
    data:{labels:[],datasets:[{label:"Edges/sec",data:[],borderColor:"#fab387",backgroundColor:"rgba(250,179,135,.15)",fill:true,pointRadius:0,tension:.3}]},
    options:{...b,scales:{x:{display:false},y:{...ax,beginAtZero:true,title:{display:true,text:"edges/s",color:"#6c7086"}}}}});

  // Protocol distribution doughnut
  protocolChart=new Chart(document.getElementById("protocol-chart"),{type:"doughnut",
    data:{labels:[],datasets:[{data:[],backgroundColor:["#89b4fa","#a6e3a1","#fab387","#cba6f7","#f38ba8","#94e2d5","#f9e2af","#89b4fa","#a6e3a1","#fab387"],borderWidth:0}]},
    options:{responsive:true,plugins:{legend:{position:"right",labels:{color:"#9399b2",font:{size:10},padding:8,boxWidth:12}}}}});

  // Top codes horizontal bar
  topcodesChart=new Chart(document.getElementById("topcodes-chart"),{type:"bar",
    data:{labels:[],datasets:[{label:"Count",data:[],backgroundColor:"rgba(137,180,250,.6)",borderColor:"#89b4fa",borderWidth:1,borderRadius:4}]},
    options:{...b,indexAxis:"y",scales:{x:{...ax,beginAtZero:true},y:{...ax,ticks:{color:"#f9e2af",font:{size:10,family:"Courier New"}}}},plugins:{legend:{display:false}}}});
}

// ── Mobile sidebar ──────────────────────────────────────────
function toggleSidebar(){
  const sb=document.getElementById("sidebar"),hb=document.getElementById("hamburger"),ov=document.getElementById("sidebar-overlay");
  sb.classList.toggle("open");hb.classList.toggle("open");ov.classList.toggle("open");
}

// ── Mobile bottom nav ───────────────────────────────────────
document.querySelectorAll(".bnav-item[data-tab]").forEach(btn=>{
  btn.addEventListener("click",()=>{
    const tab=btn.dataset.tab;
    if(tab==="more")return;
    closeMobileMore();
    switchTab(tab);
    document.querySelectorAll(".bnav-item").forEach(b=>b.classList.remove("active"));
    btn.classList.add("active");
  });
});
function toggleMobileMore(){document.getElementById("mobile-more-menu").classList.toggle("open");}
function closeMobileMore(){document.getElementById("mobile-more-menu").classList.remove("open");}

// ── Touch swipe for tabs ─────────────────────────────────────
let touchStartX=0,touchStartY=0,swiping=false;
document.addEventListener("touchstart",e=>{
  if(e.target.closest("canvas,input,textarea,select,.modal"))return;
  touchStartX=e.touches[0].clientX;touchStartY=e.touches[0].clientY;swiping=true;
},{passive:true});
document.addEventListener("touchend",e=>{
  if(!swiping)return;swiping=false;
  const dx=e.changedTouches[0].clientX-touchStartX;
  const dy=e.changedTouches[0].clientY-touchStartY;
  if(Math.abs(dx)<60||Math.abs(dy)>Math.abs(dx)*0.7)return;
  const dir=dx>0?-1:1;
  const newIdx=Math.max(0,Math.min(TAB_ORDER.length-1,currentTabIdx+dir));
  if(newIdx!==currentTabIdx){switchTab(TAB_ORDER[newIdx]);}
},{passive:true});

// ── Pull to refresh ──────────────────────────────────────────
let pullStartY=0,pulling=false;
document.addEventListener("touchstart",e=>{
  if(window.scrollY===0&&e.touches[0].clientY<200){pullStartY=e.touches[0].clientY;pulling=true;}
},{passive:true});
document.addEventListener("touchmove",e=>{
  if(!pulling)return;
  const dy=e.touches[0].clientY-pullStartY;
  if(dy>60&&dy<200){document.getElementById("pull-indicator").classList.add("visible");}
},{passive:true});
document.addEventListener("touchend",()=>{
  if(pulling&&document.getElementById("pull-indicator").classList.contains("visible")){
    document.getElementById("pull-indicator").classList.remove("visible");
    refreshDashboard();
  }
  pulling=false;
},{passive:true});
async function refreshDashboard(){
  toast("Refreshing…","info");
  await Promise.all([loadBlinds(),loadSchedules(),loadAnalytics(),pollNoise()]);
  const s=await api("/api/stats");if(s)updateStats(s);
  toast("Refreshed","success");
}

// ── WebSocket ────────────────────────────────────────────────
function connectWS(){
  const p=location.protocol==="https:"?"wss":"ws";
  ws=new WebSocket(`${p}://${location.host}/ws`);
  ws.onopen=()=>{wsRetry=0;setStatus("ws-status","green","WS: Connected");document.getElementById("reconnect-banner").style.display="none";if(ws._pingInterval)clearInterval(ws._pingInterval);ws._pingInterval=setInterval(()=>{if(ws.readyState===1)ws.send(JSON.stringify({type:"ping"}));},30000);};
  ws.onmessage=e=>{const m=JSON.parse(e.data);if(m.type==="init")handleInit(m.data);else if(m.type==="signal")handleSignal(m.data);else if(m.type==="hardware_status")updateHwStatus(m.connected);};
  ws.onclose=()=>{if(ws._pingInterval)clearInterval(ws._pingInterval);setStatus("ws-status","red","WS: Disconnected");document.getElementById("reconnect-banner").style.display="flex";wsRetry=Math.min(wsRetry+1,6);setTimeout(connectWS,1000*wsRetry);};
  ws.onerror=()=>ws.close();
}
function handleInit(d){
  gpioAvailable=d.gpio_available;backendName=d.backend||"mock";settings=d.settings||{};
  setStatus("gpio-status",gpioAvailable?"green":"red",`GPIO: ${gpioAvailable?"Active":"Unavailable"}`);
  setStatus("backend-status",gpioAvailable?"green":"orange",`Backend: ${backendName}`);
  updateHwStatus(d.hardware_connected);
  updateStats(d.stats);applySettings(settings);
}
function handleSignal(sig){
  const now=sig.timestamp||Date.now()/1000,tl=new Date(now*1000).toLocaleTimeString();
  if(sig.type==="rx"){rxBuf.push({x:now,y:sig.code});if(rxBuf.length>MAX_PTS)rxBuf.shift();animateCounter(document.getElementById("stat-rx"),(parseInt(document.getElementById("stat-rx").textContent)||0)+1);}
  else{txBuf.push({x:now,y:sig.code});if(txBuf.length>MAX_PTS)txBuf.shift();animateCounter(document.getElementById("stat-tx"),(parseInt(document.getElementById("stat-tx").textContent)||0)+1);}
  document.getElementById("stat-last").textContent=sig.code;
  const td=timelineChart.data;td.labels.push(tl);if(td.labels.length>MAX_PTS)td.labels.shift();
  if(sig.type==="rx"){td.datasets[0].data.push(sig.code);td.datasets[1].data.push(null);}
  else{td.datasets[0].data.push(null);td.datasets[1].data.push(sig.code);}
  if(td.datasets[0].data.length>MAX_PTS){td.datasets[0].data.shift();td.datasets[1].data.shift();}
  timelineChart.update("none");
  rxChart.data.datasets[0].data=rxBuf.map(p=>({x:p.x-(rxBuf[0]?.x||0),y:p.y}));rxChart.update("none");
  txChart.data.datasets[0].data=txBuf.map(p=>({x:p.x-(txBuf[0]?.x||0),y:p.y}));txChart.update("none");
  addFeedItem(sig,tl);feedCount++;document.getElementById("feed-count").textContent=feedCount;
  if(sig.type==="rx")addRxRow(sig,tl);
  if(learnTarget&&sig.type==="rx"){
    document.getElementById(`bm-code-${learnTarget}`).value=sig.code;
    document.getElementById("bm-protocol").value=sig.protocol||1;
    document.getElementById("bm-pulse").value=sig.pulselength||350;
    document.getElementById("learn-status").innerHTML=`<span style="color:var(--green)">✅ Captured <strong>${sig.code}</strong> for ${learnTarget.toUpperCase()}</span>`;
    learnTarget=null;
  }
  if(isRecording&&sig.type==="rx"){
    recordedSignals.push({code:sig.code,protocol:sig.protocol,pulselength:sig.pulselength,delay_ms:100});
    document.getElementById("rec-status").innerHTML=`<span class="badge badge-red">⏺ ${recordedSignals.length} signals</span>`;
  }
  if(sig.type==="rx"&&settings.audio_alerts!=="false")playBeep();
}

function playBeep(){try{if(!audioCtx)audioCtx=new(window.AudioContext||window.webkitAudioContext)();const o=audioCtx.createOscillator(),g=audioCtx.createGain();o.connect(g);g.connect(audioCtx.destination);o.frequency.value=880;g.gain.value=0.06;o.start();o.stop(audioCtx.currentTime+0.06);}catch(e){}}

function addFeedItem(sig,tl){
  const f=document.getElementById("live-feed"),el=document.createElement("div");
  el.className=`signal-item ${sig.type}`;
  el.innerHTML=`<span class="time">${tl}</span><span class="dir ${sig.type}">${sig.type.toUpperCase()}</span><span class="code">${sig.code}</span><span class="meta">P${sig.protocol} ${sig.pulselength}µs</span>${sig.matched_blind?`<span class="match">🪟 ${esc(sig.matched_blind)}→${esc(sig.matched_action)}</span>`:""}${sig.mock?'<span class="meta">(mock)</span>':""}`;
  f.prepend(el);while(f.children.length>50)f.removeChild(f.lastChild);
}
function addRxRow(sig,tl){
  const tb=document.getElementById("rx-tbody"),tr=document.createElement("tr");
  tr.innerHTML=`<td>${tl}</td><td>${sig.code}</td><td>${sig.protocol}</td><td>${sig.pulselength}</td><td>${sig.matched_blind?esc(sig.matched_blind)+"→"+esc(sig.matched_action):"—"}</td><td><button class="btn btn-sm" onclick="copyCode(${sig.code})">📋</button><button class="btn btn-sm" onclick="retransmit(${sig.code},${sig.protocol},${sig.pulselength})">📤</button><button class="btn btn-sm" onclick="saveAsCustom(${sig.code},${sig.protocol},${sig.pulselength})">💾</button></td>`;
  tb.prepend(tr);while(tb.children.length>80)tb.removeChild(tb.lastChild);
}

// ── Tabs ─────────────────────────────────────────────────────
document.querySelectorAll(".nav-links li").forEach(li=>li.addEventListener("click",()=>{
  switchTab(li.dataset.tab);
  if(window.innerWidth<=768){toggleSidebar();}
}));
function switchTab(tab){
  const newIdx=TAB_ORDER.indexOf(tab);
  document.querySelectorAll(".nav-links li").forEach(l=>l.classList.remove("active"));
  document.querySelector(`.nav-links li[data-tab="${tab}"]`)?.classList.add("active");
  document.querySelectorAll(".tab").forEach(t=>t.classList.remove("active"));
  const section=document.getElementById("tab-"+tab);
  if(section)section.classList.add("active");
  // Update bottom nav
  document.querySelectorAll(".bnav-item").forEach(b=>{b.classList.remove("active");if(b.dataset.tab===tab)b.classList.add("active");});
  currentTabIdx=newIdx>=0?newIdx:0;
  if(tab==="blinds")loadBlinds();if(tab==="history")loadHistory();if(tab==="signals")loadCustomSignals();
  if(tab==="settings")loadSettings();if(tab==="diagnostics")loadDiagnostics();if(tab==="recordings")loadRecordings();
  if(tab==="groups")loadGroups();if(tab==="schedules")loadSchedules();
  if(tab==="dashboard"){loadAnalytics();pollNoise();}
  closeMobileMore();
}

async function api(u,o={}){try{const opts={...o};if(o.method&&o.method!=="GET")opts.headers={"Content-Type":"application/json",...(o.headers||{})};const r=await fetch(u,opts);if(!r.ok)throw new Error(`HTTP ${r.status}`);return await r.json();}catch(e){toast("API: "+e.message,"error");return null;}}

function setChartHeight(id,h){const c=document.getElementById(id);c.style.height=h+"px";c.height=h;if(id==="rx-chart")rxChart.resize();}

// ── Analytics / Dashboard charts ────────────────────────────
async function loadAnalytics(){
  const d=await api("/api/analytics");
  if(!d)return;
  // Protocol chart
  if(d.protocols?.length){
    protocolChart.data.labels=d.protocols.map(p=>"P"+p.protocol);
    protocolChart.data.datasets[0].data=d.protocols.map(p=>p.count);
    protocolChart.update();
  }
  // Top codes chart
  if(d.top_codes?.length){
    const top=d.top_codes.slice(0,8);
    topcodesChart.data.labels=top.map(c=>String(c.code));
    topcodesChart.data.datasets[0].data=top.map(c=>c.count);
    topcodesChart.update();
  }
  // Hourly heatmap
  drawHeatmap(d.hourly||[]);
}

function drawHeatmap(hourly){
  const canvas=document.getElementById("heatmap-canvas");
  if(!canvas)return;
  const ctx=canvas.getContext("2d");
  const w=canvas.width=canvas.offsetWidth*2;
  const h=canvas.height=200;
  ctx.clearRect(0,0,w,h);
  const data=new Array(24).fill(0);
  hourly.forEach(r=>{data[r.hour]=(data[r.hour]||0)+r.count;});
  const max=Math.max(...data,1);
  const cellW=w/24;
  const cellH=h;
  for(let i=0;i<24;i++){
    const intensity=data[i]/max;
    const r=Math.round(15+intensity*120);
    const g=Math.round(17+intensity*80);
    const b=Math.round(23+intensity*200);
    ctx.fillStyle=`rgb(${r},${g},${b})`;
    ctx.fillRect(i*cellW,0,cellW-2,cellH-20);
    ctx.fillStyle="#6c7086";
    ctx.font=`${Math.round(w/60)}px monospace`;
    ctx.textAlign="center";
    ctx.fillText(String(i).padStart(2,"0"),i*cellW+cellW/2,cellH-4);
    if(data[i]>0){
      ctx.fillStyle="#9399b2";
      ctx.font=`bold ${Math.round(w/70)}px monospace`;
      ctx.fillText(data[i],i*cellW+cellW/2,cellH/2+5);
    }
  }
}

// ── Noise polling ────────────────────────────────────────────
async function pollNoise(){
  const d=await api("/api/noise-level");
  if(!d)return;
  const fill=document.getElementById("noise-gauge-fill");
  const level=Math.min(100,d.noise_level||0);
  fill.style.width=level+"%";
  fill.className="noise-gauge-fill"+(level>60?" high":level>30?" moderate":"");
  document.getElementById("noise-snr").textContent=`SNR: ${d.snr}`;
  document.getElementById("noise-snr").className=`badge ${d.snr>1?"badge-green":d.snr>0.3?"badge-orange":"badge-red"}`;
  document.getElementById("noise-level-text").textContent=`${d.signal_count} signals/min · ${d.unique_codes} unique codes · ${d.matched_count||0} matched`;
}

// ── Waveform drawing ────────────────────────────────────────
function drawWaveform(pulses){
  const container=document.getElementById("waveform-container");
  const canvas=document.getElementById("waveform-canvas");
  if(!canvas||!pulses?.length)return;
  container.style.display="block";
  const ctx=canvas.getContext("2d");
  const w=canvas.width=canvas.offsetWidth*2;
  const h=canvas.height=160;
  ctx.clearRect(0,0,w,h);
  // pulses can be [[state,dur],...] tuples or flat [dur,...] array
  const isTuple=Array.isArray(pulses[0]);
  const durations=isTuple?pulses.map(p=>p[1]):pulses;
  const totalDur=durations.reduce((a,b)=>a+b,0);
  const scale=w/totalDur;
  let x=0,high=isTuple?!!pulses[0][0]:true;
  ctx.strokeStyle="#89b4fa";ctx.lineWidth=2;ctx.beginPath();
  ctx.moveTo(0,high?20:h-20);
  for(let i=0;i<durations.length;i++){
    const dur=durations[i];
    if(isTuple)high=!!pulses[i][0];
    const px=dur*scale;
    const y=high?20:h-20;
    ctx.lineTo(x,y);
    x+=px;
    ctx.lineTo(x,y);
    if(!isTuple)high=!high;
  }
  ctx.stroke();
  ctx.fillStyle="#6c7086";ctx.font="18px monospace";
  ctx.fillText("HIGH",4,16);ctx.fillText("LOW",4,h-4);
  ctx.fillText(`${Math.round(totalDur)}µs total · ${durations.length} pulses`,w/2-100,h-4);
}

// ── Edge activity monitor ────────────────────────────────────
async function pollEdges(){
  const d=await api("/api/sniff/status");
  if(!d)return;
  const ec=d.edge_count||0,rate=Math.max(0,ec-lastEdgeCount);lastEdgeCount=ec;
  document.getElementById("edge-rate").textContent=`${rate} edges/s`;
  document.getElementById("edge-rate").className=rate>100?"badge badge-green":rate>0?"badge badge-orange":"badge badge-red";
  const live=document.getElementById("rx-live-label");
  if(live){
    if(rate>0){live.className="badge badge-green";live.textContent=`● RF activity detected (${rate}/s)`;}
    else if(ec>0){live.className="badge badge-orange";live.textContent="● Receiver idle (edges seen)";}
    else{live.className="badge badge-red";live.textContent="● No RF edges yet";}
  }
  const total=document.getElementById("edge-total");
  if(total)total.textContent=`Total edges seen: ${ec}`;
  const ed=edgeChart.data;ed.labels.push("");if(ed.labels.length>60)ed.labels.shift();
  ed.datasets[0].data.push(rate);if(ed.datasets[0].data.length>60)ed.datasets[0].data.shift();
  edgeChart.update("none");
}

// ── Sniff mode ───────────────────────────────────────────────
let remotePoll=null;
let sniffTopResults=null;

async function toggleSniff(){
  if(sniffActive){
    sniffActive=false;
    if(sniffPoll){clearInterval(sniffPoll);sniffPoll=null;}
    if(remotePoll){clearInterval(remotePoll);remotePoll=null;}
    document.getElementById("sniff-btn").disabled=true;
    document.getElementById("sniff-btn").textContent="⏳ Stopping…";
    const r=await api("/api/sniff/stop",{method:"POST"});
    document.getElementById("sniff-btn").disabled=false;
    document.getElementById("sniff-btn").textContent="▶ Start Listening";
    document.getElementById("sniff-btn").classList.remove("btn-rec");
    document.getElementById("sniff-badge").textContent="Stopped";
    document.getElementById("sniff-badge").className="badge badge-orange";
    if(r&&r.frequencies){sniffTopResults=r.frequencies;renderFrequencies(r.frequencies);renderTopSignals(r.frequencies);}
    if(r&&r.data){document.getElementById("sniff-info").textContent=`Captured ${r.data.packets?.length||0} packets, ${r.data.raw_edge_count||0} raw edges`;}
    pollRemotes();
  }else{
    sniffActive=true;sniffTopResults=null;
    document.getElementById("top-signals-table").innerHTML='<div class="help-text">Listening… press your remote, then hit Stop to see results.</div>';
    await api("/api/sniff/start",{method:"POST"});
    document.getElementById("sniff-btn").textContent="⏹ Stop Listening";
    document.getElementById("sniff-btn").classList.add("btn-rec");
    document.getElementById("sniff-badge").textContent="⏺ Listening…";
    document.getElementById("sniff-badge").className="badge badge-red";
    document.getElementById("sniff-info").textContent="Press your remote button several times now…";
    document.getElementById("freq-chart").innerHTML="";
    sniffPoll=setInterval(pollSniff,800);
    remotePoll=setInterval(pollRemotes,1500);
  }
}
async function pollSniff(){if(!sniffActive)return;const d=await api("/api/sniff/status");if(!d)return;if(!d.active){sniffActive=false;return;}if(d.frequencies&&d.frequencies.length)renderFrequencies(d.frequencies);document.getElementById("sniff-info").textContent=`${d.data?.packets?.length||0} packets decoded, ${d.edge_count||0} total edges`;}
async function clearSniff(){if(sniffPoll){clearInterval(sniffPoll);sniffPoll=null;}if(remotePoll){clearInterval(remotePoll);remotePoll=null;}sniffActive=false;sniffTopResults=null;await api("/api/sniff/start",{method:"POST"});await api("/api/sniff/stop",{method:"POST"});document.getElementById("freq-chart").innerHTML="";document.getElementById("sniff-info").textContent="";document.getElementById("detected-remotes").innerHTML="";document.getElementById("top-signals-table").innerHTML='<div class="help-text">Click Start, press remote, then Stop to see top signals.</div>';document.getElementById("sniff-btn").textContent="▶ Start Listening";document.getElementById("sniff-btn").classList.remove("btn-rec");document.getElementById("sniff-badge").textContent="Ready";document.getElementById("sniff-badge").className="badge badge-green";}

function renderTopSignals(freqs){
  const el=document.getElementById("top-signals-table");
  if(!freqs||!freqs.length){el.innerHTML='<div class="help-text">No signals captured.</div>';return;}
  const sorted=[...freqs].sort((a,b)=>b.count-a.count);
  let html=`<table class="data-table"><thead><tr><th>#</th><th>Code</th><th>Count</th><th>Noise</th><th>Spike</th><th>Verdict</th><th>Actions</th></tr></thead><tbody>`;
  sorted.slice(0,25).forEach((f,i)=>{
    const isRemote=f.is_likely_remote;const ratio=f.spike_ratio||0;
    const verdict=isRemote?'<span style="color:var(--green);font-weight:700">🟢 Remote</span>':ratio>1.5?'<span style="color:var(--yellow)">🟡 Maybe</span>':'<span style="color:var(--fg3)">⚪ Noise</span>';
    html+=`<tr style="${isRemote?'background:rgba(166,227,161,.08)':''}"><td>${i+1}</td><td style="font-family:monospace;font-weight:700;color:var(--accent)">${f.code}</td><td><strong>${f.count}</strong></td><td>${f.noise_count||0}</td><td><span style="color:${ratio>3?'var(--green)':ratio>1.5?'var(--yellow)':'var(--fg3)'}">${ratio}×</span></td><td>${verdict}</td><td><button class="btn btn-sm" onclick="selectRemoteCode(${f.code},1,350)">✅</button><button class="btn btn-sm" onclick="saveAsCustom(${f.code},1,350)">💾</button><button class="btn btn-sm" onclick="copyCode(${f.code})">📋</button><button class="btn btn-sm" onclick="retransmit(${f.code},1,350)">📤</button></td></tr>`;
  });
  el.innerHTML=html+`</tbody></table>`;
}

async function calibrateNoise(){toast("Calibrating noise baseline (3s)…","info");const r=await api("/api/sniff/calibrate",{method:"POST"});if(r&&r.noise_codes)toast(`Noise baseline: ${r.noise_codes} codes`,"success");else toast("Calibration done","success");}
async function pollRemotes(){const d=await api("/api/sniff/remotes");if(!d)return;renderDetectedRemotes(d.remotes||[],document.getElementById("detected-remotes"));renderDashRemotes(d.remotes||[]);}

function renderDetectedRemotes(remotes,el){
  if(!remotes.length){el.innerHTML='<div class="help-text" style="padding:.5rem">No remote signals detected yet.</div>';return;}
  el.innerHTML=remotes.map(r=>{
    const conf=Math.min(100,Math.round(r.confidence*100));const isRemote=r.is_remote;
    return `<div class="remote-card ${isRemote?'confirmed':''}">
      <div><span style="font-size:1.3rem">${isRemote?'📡':'📻'}</span></div>
      <div class="code-value">${r.code}</div>
      <div class="meta">${isRemote?'🟢 REMOTE':'⚪ Noise?'} · ×${r.count} · P${r.protocol||'?'} · ${r.pulselength||'?'}µs${r.burst_count?` · ${r.burst_count} bursts`:''}</div>
      <div class="confidence-bar"><div class="fill" style="width:${conf}%;background:${isRemote?'var(--green)':'var(--fg3)'}"></div></div>
      <span style="font-size:.75rem;color:${isRemote?'var(--green)':'var(--fg3)'};">${conf}%</span>
      <div class="actions">
        <button class="btn btn-sm" onclick="selectRemoteCode(${r.code},${r.protocol||1},${r.pulselength||350})">✅</button>
        <button class="btn btn-sm" onclick="saveAsCustom(${r.code},${r.protocol||1},${r.pulselength||350})">💾</button>
        <button class="btn btn-sm" onclick="copyCode(${r.code})">📋</button>
        <button class="btn btn-sm" onclick="retransmit(${r.code},${r.protocol||1},${r.pulselength||350})">📤</button>
      </div></div>`;
  }).join("");
}
function renderDashRemotes(remotes){
  const el=document.getElementById("dash-remotes");if(!el)return;
  const confirmed=remotes.filter(r=>r.is_remote);
  if(!confirmed.length){el.innerHTML='<div class="help-text">No remotes detected.</div>';return;}
  el.innerHTML=confirmed.map(r=>`<div style="display:flex;align-items:center;gap:.5rem;margin:.3rem 0;padding:.4rem .6rem;background:var(--bg3);border-radius:8px;border-left:3px solid var(--green)">
    <span>📡</span><span style="font-family:monospace;font-weight:700;color:var(--accent)">${r.code}</span>
    <span class="noise-stat">×${r.count}</span><span class="noise-stat">${Math.round(r.confidence*100)}%</span>
    <button class="btn btn-sm" onclick="selectRemoteCode(${r.code},${r.protocol||1},${r.pulselength||350})" style="margin-left:auto">✅</button>
  </div>`).join("");
}
function selectRemoteCode(code,protocol,pulse){showBlindModal();setTimeout(()=>{document.getElementById("bm-protocol").value=protocol;document.getElementById("bm-pulse").value=pulse;const action=prompt("Assign code "+code+" to which action?\nType: up, down, or stop","up");const field={"up":"bm-code-up","down":"bm-code-down","stop":"bm-code-stop"}[action||"up"]||"bm-code-up";document.getElementById(field).value=code;toast(`Code ${code} → ${(action||"up").toUpperCase()}`,"success");},100);}
function renderFrequencies(freqs){
  const el=document.getElementById("freq-chart");
  if(!freqs.length){el.innerHTML='<div class="help-text">No codes yet…</div>';return;}
  const maxCnt=freqs[0].count;
  el.innerHTML=freqs.slice(0,15).map(f=>{
    const w=Math.max(4,Math.round(f.count/maxCnt*100));const isBest=f===freqs[0]&&f.count>=3;
    return `<div class="freq-bar"><span class="code-val">${f.code}</span><div class="bar" style="width:${w}%;${isBest?'background:var(--green)':''}"></div><span class="cnt">×${f.count}</span>
      <button class="btn btn-sm" onclick="selectRemoteCode(${f.code},1,350)">✅</button><button class="btn btn-sm" onclick="copyCode(${f.code})">📋</button>
      ${isBest?'<span style="color:var(--green);font-weight:700;font-size:.72rem">⭐</span>':''}</div>`;
  }).join("");
}

// ── Blinds ───────────────────────────────────────────────────
async function loadBlinds(){blindsList=await api("/api/blinds")||[];blindStates=await api("/api/blind-states")||{};renderBlinds();renderQuickControls();animateCounter(document.getElementById("stat-blinds"),blindsList.length);}
function renderBlinds(){
  const el=document.getElementById("blinds-list");
  if(!blindsList.length){el.innerHTML='<div class="empty-state"><span class="icon">🪟</span>No blinds yet. Add one to get started!</div>';return;}
  el.innerHTML=blindsList.map(b=>{
    const st=blindStates[b.id];const stateClass=st?st.action:'unknown';const stateLabel=st?st.action.toUpperCase():'—';
    return `<div class="blind-card">
    <div class="blind-name"><span class="blind-state-dot ${stateClass}"></span>${esc(b.name)} <span class="blind-badge ${b.code_type}">${b.code_type}</span></div>
    <div class="blind-location">📍 ${esc(b.location||"—")} <span class="help-text" style="margin-left:.5rem">${stateLabel}</span></div>
    <div class="blind-codes">▲${b.code_up||"—"} ▼${b.code_down||"—"} ⏹${b.code_stop||"—"} P${b.protocol} ${b.pulselength}µs</div>
    <div class="blind-controls"><button class="btn btn-up btn-sm" onclick="controlBlind(${b.id},'up')">▲ Up</button><button class="btn btn-stop btn-sm" onclick="controlBlind(${b.id},'stop')">⏹ Stop</button><button class="btn btn-down btn-sm" onclick="controlBlind(${b.id},'down')">▼ Down</button></div>
    <div class="blind-actions"><button class="btn btn-sm" onclick="editBlind(${b.id})">✏️</button><button class="btn btn-sm btn-danger" onclick="deleteBlind(${b.id})">🗑️</button></div>
  </div>`;}).join("");
}
function renderQuickControls(){
  const el=document.getElementById("quick-controls");
  if(!blindsList.length){el.innerHTML='<div class="empty-state">No blinds</div>';return;}
  el.innerHTML=blindsList.map(b=>{const st=blindStates[b.id];const sc=st?st.action:'unknown';
    return `<div class="qc-blind"><span class="blind-state-dot ${sc}"></span><span class="qc-name">${esc(b.name)}</span>
    <button class="btn btn-up btn-sm" onclick="controlBlind(${b.id},'up')">▲</button>
    <button class="btn btn-stop btn-sm" onclick="controlBlind(${b.id},'stop')">⏹</button>
    <button class="btn btn-down btn-sm" onclick="controlBlind(${b.id},'down')">▼</button></div>`;}).join("");
}
async function controlBlind(id,a){const r=await api(`/api/blinds/${id}/control`,{method:"POST",body:JSON.stringify({action:a})});if(r){toast(`${a.toUpperCase()}`,"success");blindStates[id]={action:a,timestamp:Date.now()/1000};renderBlinds();renderQuickControls();}}
async function batchControl(a){const r=await api("/api/blinds/batch",{method:"POST",body:JSON.stringify({action:a})});if(r){toast(`${a.toUpperCase()} → ${r.length} blinds`,"success");blindsList.forEach(b=>{blindStates[b.id]={action:a,timestamp:Date.now()/1000};});renderBlinds();renderQuickControls();}}
function showBlindModal(b=null){
  document.getElementById("blind-modal-title").textContent=b?"Edit Blind":"Add Blind";
  document.getElementById("bm-id").value=b?b.id:"";document.getElementById("bm-name").value=b?b.name:"";
  document.getElementById("bm-location").value=b?b.location:"";
  document.getElementById("bm-code-up").value=b?b.code_up||"":"";document.getElementById("bm-code-down").value=b?b.code_down||"":"";
  document.getElementById("bm-code-stop").value=b?b.code_stop||"":"";document.getElementById("bm-protocol").value=b?b.protocol:"1";
  document.getElementById("bm-pulse").value=b?b.pulselength:"350";document.getElementById("bm-code-type").value=b?b.code_type:"static";
  document.getElementById("bm-notes").value=b?b.notes:"";document.getElementById("learn-status").textContent="";
  document.getElementById("blind-modal").classList.add("open");
}
function closeBlindModal(){document.getElementById("blind-modal").classList.remove("open");}
function editBlind(id){const b=blindsList.find(x=>x.id===id);if(b)showBlindModal(b);}
async function saveBlind(){
  const id=document.getElementById("bm-id").value;
  const d={name:document.getElementById("bm-name").value,location:document.getElementById("bm-location").value,code_up:parseInt(document.getElementById("bm-code-up").value)||null,code_down:parseInt(document.getElementById("bm-code-down").value)||null,code_stop:parseInt(document.getElementById("bm-code-stop").value)||null,protocol:parseInt(document.getElementById("bm-protocol").value),pulselength:parseInt(document.getElementById("bm-pulse").value),code_type:document.getElementById("bm-code-type").value,notes:document.getElementById("bm-notes").value};
  if(!d.name){toast("Name required","error");return;}
  await api(id?`/api/blinds/${id}`:"/api/blinds",{method:id?"PUT":"POST",body:JSON.stringify(d)});
  closeBlindModal();toast("Saved","success");loadBlinds();
}
async function deleteBlind(id){if(!confirm("Delete this blind?"))return;await api(`/api/blinds/${id}`,{method:"DELETE"});toast("Deleted","success");loadBlinds();}
function learnCode(t){learnTarget=t;document.getElementById("learn-status").innerHTML=`<span style="color:var(--orange)">⏳ Press ${t.toUpperCase()} on remote…</span>`;}

// ── Groups ──────────────────────────────────────────────────
async function loadGroups(){groupsList=await api("/api/groups")||[];if(!blindsList.length)blindsList=await api("/api/blinds")||[];renderGroups();}
function renderGroups(){
  const el=document.getElementById("groups-list");
  if(!groupsList.length){el.innerHTML='<div class="empty-state"><span class="icon">🏠</span>No groups yet.</div>';return;}
  el.innerHTML=groupsList.map(g=>{
    const names=g.blind_ids.map(id=>{const b=blindsList.find(x=>x.id===id);return b?esc(b.name):`#${id}`;});
    return `<div class="group-card"><div class="group-header"><span class="group-icon">${g.icon||'🏠'}</span><span class="group-name">${esc(g.name)}</span></div>
      <div class="group-blinds">${names.length?names.map(n=>`<span class="noise-stat">${n}</span>`).join(""):'<em class="help-text">Empty</em>'}</div>
      <div class="group-controls"><button class="btn btn-up btn-sm" onclick="controlGroup(${g.id},'up')">▲ Up</button><button class="btn btn-stop btn-sm" onclick="controlGroup(${g.id},'stop')">⏹ Stop</button><button class="btn btn-down btn-sm" onclick="controlGroup(${g.id},'down')">▼ Down</button></div>
      <div class="blind-actions"><button class="btn btn-sm" onclick="editGroup(${g.id})">✏️</button><button class="btn btn-sm btn-danger" onclick="deleteGroup(${g.id})">🗑️</button></div></div>`;
  }).join("");
}
async function controlGroup(id,a){const r=await api(`/api/groups/${id}/control`,{method:"POST",body:JSON.stringify({action:a})});if(r)toast(`${a.toUpperCase()} → ${r.length} blinds`,"success");}
function showGroupModal(g=null){
  document.getElementById("group-modal-title").textContent=g?"Edit Group":"New Group";
  document.getElementById("gm-id").value=g?g.id:"";document.getElementById("gm-name").value=g?g.name:"";document.getElementById("gm-icon").value=g?g.icon||"🏠":"🏠";
  const picker=document.getElementById("gm-blinds-list");const sel=g?g.blind_ids:[];
  picker.innerHTML=blindsList.map(b=>`<label><input type="checkbox" value="${b.id}" ${sel.includes(b.id)?'checked':''}><span>${esc(b.name)}</span></label>`).join("");
  document.getElementById("group-modal").classList.add("open");
}
function closeGroupModal(){document.getElementById("group-modal").classList.remove("open");}
function editGroup(id){const g=groupsList.find(x=>x.id===id);if(g)showGroupModal(g);}
async function saveGroup(){
  const id=document.getElementById("gm-id").value;
  const d={name:document.getElementById("gm-name").value,icon:document.getElementById("gm-icon").value,blind_ids:[...document.querySelectorAll("#gm-blinds-list input:checked")].map(c=>parseInt(c.value))};
  if(!d.name){toast("Name required","error");return;}
  await api(id?`/api/groups/${id}`:"/api/groups",{method:id?"PUT":"POST",body:JSON.stringify(d)});
  closeGroupModal();toast("Saved","success");loadGroups();
}
async function deleteGroup(id){if(!confirm("Delete?"))return;await api(`/api/groups/${id}`,{method:"DELETE"});toast("Deleted","success");loadGroups();}

// ── Schedules ───────────────────────────────────────────────
async function loadSchedules(){schedulesList=await api("/api/schedules")||[];if(!blindsList.length)blindsList=await api("/api/blinds")||[];if(!groupsList.length)groupsList=await api("/api/groups")||[];renderSchedules();renderDashSchedules();}
const DAY_NAMES=["mon","tue","wed","thu","fri","sat","sun"];
const DAY_LABELS=["M","T","W","T","F","S","S"];
function renderSchedules(){
  const el=document.getElementById("schedules-list");
  if(!schedulesList.length){el.innerHTML='<div class="empty-state"><span class="icon">⏰</span>No schedules yet.</div>';return;}
  el.innerHTML=schedulesList.map(s=>{
    const target=s.target_type==="all"?"All Blinds":s.target_type==="group"?(groupsList.find(g=>g.id===s.group_id)?.name||"Group"):(blindsList.find(b=>b.id===s.target_id)?.name||"Blind");
    const icon={up:"▲",down:"▼",stop:"⏹"}[s.action]||"?";const days=s.days||[];
    return `<div class="schedule-card ${s.enabled?'':'disabled'}">
      <div class="schedule-time">${s.time}</div><div class="schedule-name">${esc(s.name)}</div>
      <div class="schedule-meta">${icon} ${s.action.toUpperCase()} → ${esc(target)}</div>
      <div class="schedule-days">${DAY_NAMES.map((d,i)=>`<span class="day-dot ${days.includes(d)||!days.length?'active':''}">${DAY_LABELS[i]}</span>`).join("")}</div>
      <div class="schedule-meta">${s.last_run?'Last: '+new Date(s.last_run*1000).toLocaleString():'Never run'}</div>
      <div style="display:flex;gap:.3rem;margin-top:.4rem;flex-wrap:wrap">
        <button class="btn btn-sm ${s.enabled?'btn-primary':''}" onclick="toggleSchedule(${s.id})">${s.enabled?'✅ On':'❌ Off'}</button>
        <button class="btn btn-sm" onclick="runScheduleNow(${s.id})">▶ Run</button>
        <button class="btn btn-sm" onclick="editSchedule(${s.id})">✏️</button>
        <button class="btn btn-sm btn-danger" onclick="deleteSchedule(${s.id})">🗑️</button>
      </div></div>`;
  }).join("");
}
function renderDashSchedules(){
  const el=document.getElementById("dash-schedules");if(!el)return;
  const enabled=schedulesList.filter(s=>s.enabled);
  if(!enabled.length){el.innerHTML='<div class="help-text">No active schedules.</div>';return;}
  el.innerHTML=enabled.slice(0,5).map(s=>`<div style="display:flex;align-items:center;gap:.5rem;margin:.3rem 0;padding:.4rem .6rem;background:var(--bg3);border-radius:8px">
    <span style="font-family:monospace;font-weight:700;color:var(--accent)">${s.time}</span>
    <span style="font-size:.82rem">${{up:"▲",down:"▼",stop:"⏹"}[s.action]||"?"} ${esc(s.name)}</span>
    <button class="btn btn-sm" onclick="runScheduleNow(${s.id})" style="margin-left:auto">▶</button></div>`).join("");
}
function showScheduleModal(s=null){
  document.getElementById("schedule-modal-title").textContent=s?"Edit Schedule":"New Schedule";
  document.getElementById("schm-id").value=s?s.id:"";document.getElementById("schm-name").value=s?s.name:"";
  document.getElementById("schm-time").value=s?s.time:"08:00";document.getElementById("schm-action").value=s?s.action:"down";
  document.getElementById("schm-target-type").value=s?s.target_type:"all";
  document.querySelectorAll("#schm-days input").forEach(cb=>{cb.checked=(s?.days||[]).includes(cb.value);});
  updateScheduleTargets();
  if(s)setTimeout(()=>{const sel=document.getElementById("schm-target-select");if(s.target_type==="blind"&&s.target_id)sel.value=s.target_id;if(s.target_type==="group"&&s.group_id)sel.value=s.group_id;},50);
  document.getElementById("schedule-modal").classList.add("open");
}
function closeScheduleModal(){document.getElementById("schedule-modal").classList.remove("open");}
function editSchedule(id){const s=schedulesList.find(x=>x.id===id);if(s)showScheduleModal(s);}
function updateScheduleTargets(){
  const type=document.getElementById("schm-target-type").value;const wrap=document.getElementById("schm-target-select-wrap");const sel=document.getElementById("schm-target-select");
  if(type==="all"){wrap.style.display="none";return;}
  wrap.style.display="block";
  sel.innerHTML=type==="blind"?blindsList.map(b=>`<option value="${b.id}">${esc(b.name)}</option>`).join(""):groupsList.map(g=>`<option value="${g.id}">${esc(g.name)}</option>`).join("");
  document.getElementById("schm-target-label").textContent=type==="blind"?"Blind":"Group";
}
async function saveSchedule(){
  const id=document.getElementById("schm-id").value;const type=document.getElementById("schm-target-type").value;
  const d={name:document.getElementById("schm-name").value,time:document.getElementById("schm-time").value,action:document.getElementById("schm-action").value,target_type:type,days:[...document.querySelectorAll("#schm-days input:checked")].map(c=>c.value)};
  if(!id)d.enabled=true; // only set enabled for new schedules
  if(type==="blind")d.target_id=parseInt(document.getElementById("schm-target-select").value);
  if(type==="group")d.group_id=parseInt(document.getElementById("schm-target-select").value);
  if(!d.name){toast("Name required","error");return;}
  await api(id?`/api/schedules/${id}`:"/api/schedules",{method:id?"PUT":"POST",body:JSON.stringify(d)});
  closeScheduleModal();toast("Saved","success");loadSchedules();
}
async function toggleSchedule(id){await api(`/api/schedules/${id}/toggle`,{method:"POST"});loadSchedules();}
async function runScheduleNow(id){const r=await api(`/api/schedules/${id}/run`,{method:"POST"});if(r)toast(`Executed: ${r.executed} blinds`,"success");loadSchedules();}
async function deleteSchedule(id){if(!confirm("Delete?"))return;await api(`/api/schedules/${id}`,{method:"DELETE"});toast("Deleted","success");loadSchedules();}

// ── TX ───────────────────────────────────────────────────────
async function manualTransmit(){
  const c=parseInt(document.getElementById("tx-code").value);if(!c){toast("Enter code","error");return;}
  const bits=parseInt(document.getElementById("tx-bits")?.value||"0");
  const body={code:c,protocol:parseInt(document.getElementById("tx-protocol").value),pulselength:parseInt(document.getElementById("tx-pulse").value),repeat:parseInt(document.getElementById("tx-repeat").value)};
  if(bits>0)body.bit_length=bits;
  const r=await api("/api/transmit",{method:"POST",body:JSON.stringify(body)});
  const el=document.getElementById("tx-result");
  if(r&&r.success)el.innerHTML=`<span style="color:var(--green)">✅ Sent ${c} via ${r.backend||"?"}${r.mock?" (mock)":""}</span>`;
  else el.innerHTML=`<span style="color:var(--red)">❌ ${r?.error||"failed"}</span>`;
}
async function txBrute(){
  const codeVal=document.getElementById("tx-code").value;const el=document.getElementById("tx-result");
  const code=parseInt(codeVal)||0;
  el.innerHTML='<span style="color:var(--yellow)">🔄 Trying all Dooya protocols…</span>';
  const r=await api("/api/dooya/brute",{method:"POST",body:JSON.stringify(code?{code}:{})});
  if(r&&!r.error)el.innerHTML=`<span style="color:var(--green)">✅ Tried ${r.combinations} combos with code ${r.code}</span>`;
  else el.innerHTML=`<span style="color:var(--red)">❌ ${r?.error||"failed"}</span>`;
}
async function retransmit(c,p,pl){await api("/api/transmit",{method:"POST",body:JSON.stringify({code:c,protocol:p,pulselength:pl,repeat:10})});toast(`Retransmitted ${c}`,"success");}
function copyCode(c){navigator.clipboard.writeText(String(c));toast("Copied!","success");}
function saveAsCustom(c,p,pl){document.getElementById("sm-code").value=c;document.getElementById("sm-protocol").value=p;document.getElementById("sm-pulse").value=pl;document.getElementById("sm-name").value="";document.getElementById("signal-modal").classList.add("open");}

// ── Raw Capture & Replay ────────────────────────────────────
let capturedPulses=null;
async function captureRawSignal(){
  const dur=parseInt(document.getElementById("capture-duration").value)||5;
  const btn=document.getElementById("capture-btn");
  btn.disabled=true;btn.textContent="🔴 Recording...";
  document.getElementById("capture-result").innerHTML='<div class="help-text">Capturing '+dur+'s — press remote NOW!</div>';
  document.getElementById("capture-actions").style.display="none";
  document.getElementById("waveform-container").style.display="none";
  const r=await api("/api/raw/capture",{method:"POST",body:JSON.stringify({duration:dur})});
  btn.disabled=false;btn.textContent="🎙️ Capture";
  if(!r||r.error){document.getElementById("capture-result").innerHTML=`<span style="color:var(--red)">❌ ${r?.error||"Failed"}</span>`;return;}
  let html=`<div style="display:flex;gap:.8rem;flex-wrap:wrap">`;
  html+=`<span class="noise-stat"><strong>Edges:</strong> ${r.total_edges}</span>`;
  html+=`<span class="noise-stat"><strong>Rate:</strong> ${Math.round(r.edge_rate)}/s</span>`;
  html+=`<span class="noise-stat"><strong>Syncs:</strong> ${r.sync_gaps}</span>`;
  html+=`<span class="noise-stat"><strong>Groups:</strong> ${r.packet_groups}</span>`;
  html+=`<span class="noise-stat"><strong>Repeat:</strong> ${r.best_repeat_count}×</span></div>`;
  if(r.raw_pulses){
    capturedPulses=r.raw_pulses;
    html+=`<div style="margin-top:.5rem;color:var(--green)">✅ ${r.pulse_count} pulses (${Math.round(r.packet_duration_us/1000)}ms)</div>`;
    if(r.short_pulse_mean)html+=`<div class="help-text">Short: ${r.short_pulse_mean}µs, Long: ${r.long_pulse_mean}µs, Ratio: ${r.ratio}:1</div>`;
    document.getElementById("capture-actions").style.display="block";
    drawWaveform(capturedPulses);
  }else{
    html+=`<div style="color:var(--orange)">⚠️ ${r.hint||"No repeating pattern."}</div>`;capturedPulses=null;
  }
  document.getElementById("capture-result").innerHTML=html;
}
async function replayRawSignal(rep){
  if(!capturedPulses){toast("No signal","error");return;}rep=rep||8;
  document.getElementById("replay-status").textContent="Transmitting...";
  const r=await api("/api/raw/replay",{method:"POST",body:JSON.stringify({pulses:capturedPulses,repeat:rep})});
  if(r&&!r.error)document.getElementById("replay-status").innerHTML=`<span style="color:var(--green)">✅ Sent ×${rep}</span>`;
  else document.getElementById("replay-status").innerHTML=`<span style="color:var(--red)">❌ ${r?.error||"Failed"}</span>`;
}
function saveRawPulses(){if(!capturedPulses)return;const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify(capturedPulses)],{type:"application/json"}));a.download="raw_pulses.json";a.click();toast("Saved","success");}

// ── Dooya Pairing ───────────────────────────────────────────
async function dooyaPair(){
  const btn=document.getElementById("pair-btn"),el=document.getElementById("pair-result");
  btn.disabled=true;btn.textContent="⏳ Pairing…";
  el.innerHTML='<div style="color:var(--yellow)">📡 Transmitting — ~60s…</div>';
  const body={command:document.getElementById("pair-command").value};
  const addr=document.getElementById("pair-address").value;if(addr)body.address=parseInt(addr);
  const r=await api("/api/dooya/pair",{method:"POST",body:JSON.stringify(body)});
  btn.disabled=false;btn.textContent="🔗 Start Pairing";
  if(r&&!r.error){el.innerHTML=`<div style="color:var(--green)">✅ Done! Tried ${r.combinations} combos, address ${r.address}.</div>`;document.getElementById("pair-address").value=r.address;}
  else el.innerHTML=`<span style="color:var(--red)">❌ ${r?.error||"Failed"}</span>`;
}

async function runLoopbackTest(){
  const b=document.getElementById("test-loop-btn"),r_el=document.getElementById("test-loop-result");
  b.disabled=true;b.textContent="⏳…";r_el.className="test-result running";r_el.textContent="TX→RX (4s)…";
  const d=await api("/api/diagnostics/loopback",{method:"POST"});b.disabled=false;b.textContent="▶ Loopback Test";
  if(!d){r_el.className="test-result fail";r_el.textContent="Failed";return;}
  if(d.success){r_el.className="test-result pass";r_el.innerHTML=`✅ OK! Code ${d.test_code} decoded. (${d.new_edges} edges)`;}
  else{r_el.className="test-result fail";r_el.innerHTML=`⚠️ No decode. ${d.codes_seen} codes, ${d.new_edges} edges.`;}
}

// ── Custom Signals ───────────────────────────────────────────
async function loadCustomSignals(){customSignals=await api("/api/custom-signals")||[];renderCustomSignals();}
function renderCustomSignals(){
  const el=document.getElementById("custom-signals-list");
  if(!customSignals.length){el.innerHTML='<div class="empty-state"><span class="icon">🔔</span>No custom signals.</div>';return;}
  el.innerHTML=customSignals.map(s=>`<div class="signal-card"><div class="signal-name">${esc(s.name)}</div><div class="signal-details">${s.code} P${s.protocol} ${s.pulselength}µs ×${s.repeat_count}</div>
    <button class="btn btn-primary btn-sm" onclick="sendCS(${s.id})">📤</button><button class="btn btn-sm btn-danger" onclick="delCS(${s.id})">🗑️</button></div>`).join("");
}
function showSignalModal(){document.getElementById("signal-modal").classList.add("open");}
function closeSignalModal(){document.getElementById("signal-modal").classList.remove("open");}
async function saveCustomSignal(){
  const d={name:document.getElementById("sm-name").value,code:parseInt(document.getElementById("sm-code").value),protocol:parseInt(document.getElementById("sm-protocol").value),pulselength:parseInt(document.getElementById("sm-pulse").value),repeat_count:parseInt(document.getElementById("sm-repeat").value),notes:document.getElementById("sm-notes")?.value||""};
  if(!d.name||!d.code){toast("Name+code required","error");return;}
  await api("/api/custom-signals",{method:"POST",body:JSON.stringify(d)});closeSignalModal();toast("Saved","success");loadCustomSignals();
}
async function sendCS(id){await api(`/api/custom-signals/${id}/send`,{method:"POST"});toast("Sent","success");}
async function delCS(id){if(!confirm("Delete?"))return;await api(`/api/custom-signals/${id}`,{method:"DELETE"});toast("Deleted","success");loadCustomSignals();}

// ── Recordings ───────────────────────────────────────────────
function toggleRecording(){
  if(isRecording){isRecording=false;document.getElementById("rec-btn").textContent="⏺ Start Recording";document.getElementById("rec-btn").classList.remove("btn-rec");
    if(recordedSignals.length){const n=prompt("Name:",`Rec ${new Date().toLocaleTimeString()}`);if(n)api("/api/recordings",{method:"POST",body:JSON.stringify({name:n,signals:recordedSignals})}).then(()=>{toast("Saved","success");loadRecordings();});}
    document.getElementById("rec-status").innerHTML="";recordedSignals=[];
  }else{isRecording=true;recordedSignals=[];document.getElementById("rec-btn").textContent="⏹ Stop";document.getElementById("rec-btn").classList.add("btn-rec");document.getElementById("rec-status").innerHTML='<span class="badge badge-red">⏺ Recording…</span>';}
}
async function loadRecordings(){const recs=await api("/api/recordings")||[];const el=document.getElementById("recordings-list");if(!recs.length){el.innerHTML='<div class="empty-state"><span class="icon">🎬</span>None.</div>';return;}el.innerHTML=recs.map(r=>{const s=typeof r.signals==="string"?JSON.parse(r.signals):r.signals;return `<div class="signal-card"><div class="signal-name">${esc(r.name)}</div><div class="signal-details">${s.length} signals</div><button class="btn btn-primary btn-sm" onclick="playRec(${r.id})">▶</button><button class="btn btn-sm btn-danger" onclick="delRec(${r.id})">🗑️</button></div>`;}).join("");}
async function playRec(id){toast("Playing…","info");const r=await api(`/api/recordings/${id}/play`,{method:"POST"});if(r)toast(`Played ${r.played}`,"success");}
async function delRec(id){if(!confirm("Delete?"))return;await api(`/api/recordings/${id}`,{method:"DELETE"});toast("Deleted","success");loadRecordings();}

// ── History ──────────────────────────────────────────────────
async function loadHistory(){const dir=document.getElementById("history-filter").value||undefined;historyData=await api(`/api/signals?limit=${HIST_SIZE}&offset=${historyPage*HIST_SIZE}${dir?"&direction="+dir:""}`)||[];renderHistory(historyData);document.getElementById("history-page").textContent=`Page ${historyPage+1}`;}
function renderHistory(data){document.getElementById("history-tbody").innerHTML=data.map(s=>`<tr><td>${new Date(s.timestamp*1000).toLocaleString()}</td><td><span class="dir ${s.direction}">${s.direction.toUpperCase()}</span></td><td>${s.code}</td><td>${s.protocol}</td><td>${s.pulselength}</td><td>${s.matched_blind_id?"#"+s.matched_blind_id:"—"}</td></tr>`).join("");}
function filterHistory(){const q=document.getElementById("history-search").value.trim().toLowerCase();if(!q){renderHistory(historyData);return;}renderHistory(historyData.filter(s=>String(s.code).includes(q)||String(s.protocol).includes(q)));}
function historyPrev(){if(historyPage>0){historyPage--;loadHistory();}}
function historyNext(){historyPage++;loadHistory();}
async function clearHistory(){if(!confirm("Clear ALL?"))return;await api("/api/signals",{method:"DELETE"});toast("Cleared","success");loadHistory();}
function clearReceiverLog(){document.getElementById("rx-tbody").innerHTML="";rxBuf.length=0;rxChart.data.datasets[0].data=[];rxChart.update();}
function exportHistory(){api("/api/signals?limit=10000").then(d=>{if(!d?.length)return toast("Empty","error");let c="Time,Dir,Code,Protocol,Pulse,Blind,Action\n";d.forEach(s=>{c+=`${new Date(s.timestamp*1000).toISOString()},${s.direction},${s.code},${s.protocol},${s.pulselength},${s.matched_blind_id||""},${s.matched_action||""}\n`;});dl("history.csv",c,"text/csv");});}

// ── Diagnostics ──────────────────────────────────────────────
async function loadDiagnostics(){
  const d=await api("/api/diagnostics");if(!d)return;
  document.querySelector("#diag-sys tbody").innerHTML=`<tr><td>Backend</td><td><strong class="${d.backend==='mock'?'warn':'ok'}">${d.backend}</strong></td></tr><tr><td>Pi Model</td><td>${d.pi_model||'<span class="warn">?</span>'}</td></tr><tr><td>CPU</td><td>${d.cpu_info||"—"}</td></tr><tr><td>GPIO Chip</td><td>${d.gpiochip}</td></tr><tr><td>RX GPIO</td><td>${d.rx_gpio} — ${d.rx_ready?'<span class="ok">✅</span>':'<span class="fail">❌</span>'}</td></tr><tr><td>TX GPIO</td><td>${d.tx_gpio} — ${d.tx_ready?'<span class="ok">✅</span>':'<span class="fail">❌</span>'}</td></tr><tr><td>Edges</td><td>${d.rx_edge_count}</td></tr><tr><td>gpiod</td><td>${d.gpiod_available?'v'+d.gpiod_version:'<span class="fail">❌</span>'}</td></tr>`;
  document.querySelector("#diag-paths tbody").innerHTML=Object.entries(d.paths).map(([p,ok])=>`<tr><td><code>${p}</code></td><td>${ok?'<span class="ok">✅</span>':'<span class="fail">❌</span>'}</td></tr>`).join("");
  document.querySelector("#diag-libs tbody").innerHTML=(d.gpiochips||[]).map(c=>`<tr><td><code>${c.path}</code></td><td>${c.label||"?"} (${c.num_lines||"?"} lines)</td></tr>`).join("");
  document.getElementById("diag-errors").innerHTML=d.init_errors?.length?'<div style="color:var(--red)">⚠️ '+d.init_errors.join("<br>")+'</div>':"";
  document.getElementById("diag-rx-pin").innerHTML=d.rx_ready?'<span class="ok">✅ Active</span>':'<span class="fail">❌</span>';
  document.getElementById("diag-tx-pin").innerHTML=d.tx_ready?'<span class="ok">✅ Active</span>':'<span class="fail">❌</span>';
}
async function runRxTest(){const b=document.getElementById("test-rx-btn"),r=document.getElementById("test-rx-result");b.disabled=true;b.textContent="⏳…";r.className="test-result running";r.textContent="Monitoring 3s…";const d=await api("/api/diagnostics/test-rx",{method:"POST",body:JSON.stringify({duration:3})});b.disabled=false;b.textContent="▶ Test Receiver";if(!d){r.className="test-result fail";r.textContent="Failed";return;}r.className=d.activity_detected?"test-result pass":"test-result fail";r.innerHTML=d.activity_detected?`✅ ${d.edge_transitions} edges — working!`:`❌ ${d.edge_transitions||0} edges`;}
async function runTxTest(){const b=document.getElementById("test-tx-btn"),r=document.getElementById("test-tx-result");b.disabled=true;b.textContent="⏳…";r.className="test-result running";r.textContent="Sending…";const d=await api("/api/diagnostics/test-tx",{method:"POST"});b.disabled=false;b.textContent="▶ Test Transmitter";if(!d){r.className="test-result fail";r.textContent="Failed";return;}r.className=d.success?"test-result pass":"test-result fail";r.innerHTML=d.success?`✅ Sent via ${d.backend}${d.mock?" (mock)":""}`:`❌ ${d.error||"failed"}`;}

// ── Settings ─────────────────────────────────────────────────
async function loadSettings(){settings=await api("/api/settings")||{};applySettings(settings);}
function applySettings(s){
  const antennaFlag=String(s.antennas_enabled).trim().toLowerCase();
  const antennasEnabled=antennaFlag!=="false"&&antennaFlag!=="0"&&antennaFlag!=="off"&&antennaFlag!=="no";
  document.getElementById("set-rx-gpio").value=s.rx_gpio||27;document.getElementById("set-tx-gpio").value=s.tx_gpio||17;
  document.getElementById("set-antennas-enabled").checked=antennasEnabled;
  document.getElementById("set-antenna-shutdown-sec").value=s.antenna_auto_shutdown_sec||0;
  setAntennaIndicator(antennasEnabled);
  document.getElementById("set-receiver-enabled").checked=s.receiver_enabled==="true";
  document.getElementById("set-auto-relay").checked=s.auto_relay==="true";
  document.getElementById("set-dedup").value=s.signal_dedup_ms||500;
  document.getElementById("set-rolling-code").checked=s.rolling_code_enabled==="true";
  document.getElementById("set-audio").checked=s.audio_alerts!=="false";
  document.getElementById("rx-gpio-label").textContent=s.rx_gpio||27;
  if(s.noise_threshold)document.getElementById("set-noise-threshold").value=s.noise_threshold;
  if(s.noise_filter)document.getElementById("set-noise-filter").checked=s.noise_filter==="true";
  if(s.noise_alerts)document.getElementById("set-noise-alerts").checked=s.noise_alerts==="true";
}
async function saveSettings(){
  const d={rx_gpio:document.getElementById("set-rx-gpio").value,tx_gpio:document.getElementById("set-tx-gpio").value,
    antennas_enabled:document.getElementById("set-antennas-enabled").checked?"true":"false",
    antenna_auto_shutdown_sec:document.getElementById("set-antenna-shutdown-sec").value,
    receiver_enabled:document.getElementById("set-receiver-enabled").checked?"true":"false",
    auto_relay:document.getElementById("set-auto-relay").checked?"true":"false",
    signal_dedup_ms:document.getElementById("set-dedup").value,
    rolling_code_enabled:document.getElementById("set-rolling-code").checked?"true":"false",
    audio_alerts:document.getElementById("set-audio").checked?"true":"false",
    noise_threshold:document.getElementById("set-noise-threshold").value,
    noise_filter:document.getElementById("set-noise-filter").checked?"true":"false",
    noise_alerts:document.getElementById("set-noise-alerts").checked?"true":"false"};
  settings=await api("/api/settings",{method:"PUT",body:JSON.stringify(d)})||settings;
  applySettings(settings);
  document.getElementById("settings-msg").innerHTML='<span style="color:var(--green)">✅ Saved</span>';toast("Saved","success");
}

// ── Export/Import ────────────────────────────────────────────
async function exportConfig(){const d=await api("/api/export");if(d)dl("rf433_config.json",JSON.stringify(d,null,2),"application/json");toast("Exported","success");}
function importConfig(){document.getElementById("import-file").click();}
async function handleImport(e){const f=e.target.files[0];if(!f)return;try{const d=JSON.parse(await f.text());const r=await api("/api/import",{method:"POST",body:JSON.stringify(d)});if(r){const parts=[];if(r.blinds)parts.push(r.blinds+" blinds");if(r.custom_signals)parts.push(r.custom_signals+" signals");if(r.groups)parts.push(r.groups+" groups");if(r.schedules)parts.push(r.schedules+" schedules");if(r.recordings)parts.push(r.recordings+" recordings");toast(`Imported: ${parts.join(", ")}`,"success");}loadBlinds();loadCustomSignals();loadGroups();loadSchedules();loadRecordings();}catch(e){toast("Bad JSON","error");}e.target.value="";}

// ── Keyboard Shortcuts ──────────────────────────────────────
function showShortcuts(){document.getElementById("shortcuts-modal").classList.add("open");}
function closeShortcuts(){document.getElementById("shortcuts-modal").classList.remove("open");}
document.addEventListener("keydown",e=>{
  if(e.target.tagName==="INPUT"||e.target.tagName==="TEXTAREA"||e.target.tagName==="SELECT")return;
  if(e.key==="Escape"){document.querySelectorAll(".modal.open").forEach(m=>m.classList.remove("open"));closeMobileMore();return;}
  if(e.key==="?"){showShortcuts();return;}
  if(e.key>="1"&&e.key<="9"&&!e.ctrlKey&&!e.metaKey){switchTab(TAB_ORDER[parseInt(e.key)-1]);return;}
  if(e.key==="0"&&!e.ctrlKey)switchTab(TAB_ORDER[9]);
  if(e.shiftKey&&e.key==="U")batchControl("up");
  if(e.shiftKey&&e.key==="D")batchControl("down");
  if(e.shiftKey&&e.key==="S")batchControl("stop");
});

// ── Helpers ──────────────────────────────────────────────────
function setStatus(id,c,t){const el=document.getElementById(id);if(!el)return;const dot=el.querySelector(".dot");const em=el.querySelector("em");if(dot)dot.className=`dot ${c}`;if(em)em.textContent=t;}
function updateHwStatus(connected){if(connected===true)setStatus("hw-status","green","RF: Connected");else if(connected===false)setStatus("hw-status","red","RF: Disconnected");else setStatus("hw-status","grey","RF: Checking…");}
function setAntennaIndicator(v){const el=document.getElementById("dash-antenna-status");if(!el)return;const sv=String(v).trim().toLowerCase();const on=sv!=="false"&&sv!=="0"&&sv!=="off"&&sv!=="no";el.className=`badge antenna-indicator ${on?"badge-green":"badge-red"}`;el.textContent=on?"📡 Antennas enabled":"🚫 Antennas disabled";}
function updateStats(s){if(!s)return;animateCounter(document.getElementById("stat-rx"),s.rx_count||0);animateCounter(document.getElementById("stat-tx"),s.tx_count||0);animateCounter(document.getElementById("stat-blinds"),s.blind_count||0);document.getElementById("stat-last").textContent=s.last_signal?s.last_signal.code:"—";setAntennaIndicator(s.antennas_enabled);}
function toast(m,t=""){const el=document.getElementById("toast");el.textContent=m;el.className=`toast show ${t}`;setTimeout(()=>el.className="toast",2500);}
function esc(s){const d=document.createElement("div");d.textContent=s;return d.innerHTML;}
function inc(id){const el=document.getElementById(id);el.textContent=parseInt(el.textContent||0)+1;}
function dl(n,c,t){const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([c],{type:t}));a.download=n;a.click();}

// ── Init ─────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded",()=>{
  initCharts();connectWS();loadBlinds();loadSchedules();loadAnalytics();pollNoise();
  setInterval(()=>{if(TAB_ORDER[currentTabIdx]==="receiver"||TAB_ORDER[currentTabIdx]==="dashboard")pollEdges();},1000);
  setInterval(()=>{if(TAB_ORDER[currentTabIdx]==="receiver"||TAB_ORDER[currentTabIdx]==="dashboard")pollRemotes();},5000);
  setInterval(pollNoise,10000);
  setInterval(async()=>{const s=await api("/api/stats");if(s)updateStats(s);},15000);
  setInterval(loadAnalytics,60000);
});
