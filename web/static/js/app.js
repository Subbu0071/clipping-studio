(() => {
  const state = { mode: "file", jobs: [], clips: [], mediaInventory: [], selectedProjectId: localStorage.getItem("clipping-studio.selected-project") || null, selectedAssetId: localStorage.getItem("clipping-studio.selected-asset") || null, jobId: null, selectedClipId: null, selectedClip: 0, polling: null, trashSelection: new Set(), trashBusy: false, exportState:"idle", inspectorTab:"trim", captionDrafts:{}, studioRequest:0 };
  const terminal = new Set(["complete", "failed", "interrupted", "cancelled"]);
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const required = ["app-shell", "page-title", "job-form", "job-status", "gallery", "stat-projects", "setting-version", "framing-control-template"];

  function text(selector, value) { const node = $(selector); if (node) node.textContent = value; }
  function formatTime(seconds) { const total = Math.max(0, Math.floor(Number(seconds) || 0)); return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`; }
  function html(selector, value) { const node = $(selector); if (node) node.innerHTML = value; }
  function escape(value) { return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c])); }
  function diag(key, value) { const node = document.querySelector(`[data-diagnostic="${key}"]`); if (node) node.textContent = value; }
  function statusLabel(job) { return job.status === "interrupted" ? "Interrupted — restart required" : `${job.status[0].toUpperCase()}${job.status.slice(1)}`; }

  function verifyMarkup() {
    const missing = required.filter((id) => !document.getElementById(id));
    if (!missing.length) return true;
    console.error("Clipping Studio UI asset mismatch: missing", missing);
    const fallback = document.createElement("div");
    fallback.className = "fatal-ui-error";
    fallback.textContent = `Dashboard assets are mismatched (missing: ${missing.join(", ")}). Restart Clipping Studio and refresh this page.`;
    document.body.prepend(fallback);
    return false;
  }

  async function api(url, options) {
    const response = await fetch(url, options);
    let payload = {};
    try { payload = await response.json(); } catch (_) { }
    if (!response.ok) throw new Error(payload.error || `Request failed (HTTP ${response.status})`);
    return payload;
  }

  function showView(name) {
    state.previewObserver?.disconnect();
    if (state.subtitle?.shortcut && name !== "subtitle-studio") { window.removeEventListener("keydown", state.subtitle.shortcut); state.subtitle.shortcut=null; }
    $$(".view").forEach((view) => view.classList.toggle("active", view.id === `view-${name}`));
    $$(".nav-item").forEach((button) => button.classList.toggle("active", button.dataset.section === name));
    text("#page-title", ({ dashboard:"Good to see you.", library:"Media library", generator:"Build your next set", editor:"Legacy Clip Editor", settings:"Local studio configuration", "subtitle-studio":"Subtitle Studio", "trim-studio":"Trim Studio", "layout-studio":"Layout Studio", "audio-studio":"Audio Studio", "visual-studio":"Visual Studio", "export-studio":"Export Studio" })[name] || "Clipping Studio");
    history.replaceState(null, "", `#${name}`);
    renderStudioShell(name);
  }

  function subtitleTimelineTime(event, track) { const rect=track.getBoundingClientRect(), x=Math.max(0,Math.min(rect.width,event.clientX-rect.left))+track.scrollLeft, duration=Number(state.subtitle?.asset?.duration||$("#subtitle-preview")?.duration||1); return Math.max(0,Math.min(duration,x/Math.max(1,track.scrollWidth)*duration)); }
  function renderSubtitleTimeline() { const timeline=$("#subtitle-timeline"), track=$("#subtitle-track"); if(!timeline||!track||!state.subtitle)return; const video=$("#subtitle-preview"), duration=Number(state.subtitle.asset.duration||video?.duration||1), zoom=Number(state.subtitle.zoom||1); timeline.style.setProperty("--timeline-width",Math.max(720,900*zoom)+"px"); track.innerHTML=(state.subtitle.captions.segments||[]).map(s=>'<button type="button" class="subtitle-block'+(state.subtitle.selectedId===s.id?' selected':'')+'" data-timeline-segment="'+escape(s.id)+'" style="left:'+(s.start/duration*100)+'%;width:'+Math.max(.6,(s.end-s.start)/duration*100)+'%"><i class="subtitle-resize left" data-edge="start"></i><span>'+escape(s.text||"Untitled segment")+'</span><i class="subtitle-resize right" data-edge="end"></i></button>').join(""); track.querySelectorAll("[data-timeline-segment]").forEach(block=>{block.addEventListener("click",event=>{if(event.target.closest(".subtitle-resize"))return;state.subtitle.selectedId=block.dataset.timelineSegment;const segment=state.subtitle.captions.segments.find(item=>item.id===state.subtitle.selectedId);if(segment){video.currentTime=segment.start;renderSubtitleSegments();}});block.addEventListener("pointerdown",event=>{if(event.button!==0)return;const segment=state.subtitle.captions.segments.find(item=>item.id===block.dataset.timelineSegment);if(!segment)return;const edge=event.target.closest(".subtitle-resize")?.dataset.edge||"move",origin=subtitleTimelineTime(event,track),start=segment.start,end=segment.end;block.setPointerCapture(event.pointerId);const move=moveEvent=>{const delta=subtitleTimelineTime(moveEvent,track)-origin,durationNow=Number(state.subtitle.asset.duration||1),length=end-start;if(edge==="start")segment.start=Math.max(0,Math.min(start+delta,end-.05));else if(edge==="end")segment.end=Math.min(durationNow,Math.max(end+delta,start+.05));else{const next=Math.max(0,Math.min(durationNow-length,start+delta));segment.start=next;segment.end=next+length;}block.style.left=(segment.start/durationNow*100)+"%";block.style.width=Math.max(.6,(segment.end-segment.start)/durationNow*100)+"%";state.subtitle.dirty=true;text("#subtitle-save-status","Unsaved timing changes");updateSubtitleOverlay();};const up=()=>{block.releasePointerCapture(event.pointerId);block.removeEventListener("pointermove",move);block.removeEventListener("pointerup",up);};block.addEventListener("pointermove",move);block.addEventListener("pointerup",up);});}); if(track.dataset.clickWired!=="1"){track.dataset.clickWired="1";track.addEventListener("click",event=>{if(event.target===track)video.currentTime=subtitleTimelineTime(event,track);});}}
  function subtitleMarkDirty(message) { if(!state.subtitle)return; state.subtitle.dirty=true;text("#subtitle-save-status",message||"Unsaved changes");renderSubtitleTimeline();updateSubtitleOverlay(); }
  function renderSubtitleSegments(){const node=$("#subtitle-segments"),segments=state.subtitle?.captions?.segments||[];if(!node)return;node.textContent="";if(!segments.length){node.textContent="No subtitle segments yet. Add one manually or generate automatic subtitles.";renderSubtitleTimeline();return;}segments.forEach(segment=>{const card=document.createElement("article");card.className="subtitle-segment-card"+(state.subtitle.selectedId===segment.id?" selected":"");card.dataset.segmentId=segment.id;const row=document.createElement("div");row.className="subtitle-segment-times";const start=document.createElement("input"),end=document.createElement("input"),textArea=document.createElement("textarea"),seek=document.createElement("button"),del=document.createElement("button");[start,end].forEach(input=>{input.className="text-input";input.type="number";input.step=".01";input.min="0";});start.value=segment.start;end.value=segment.end;textArea.className="text-input";textArea.rows=2;textArea.value=segment.text;seek.className="text-button";seek.type="button";seek.textContent="Seek";del.className="text-button danger";del.type="button";del.textContent="Delete";row.append(start,end,seek,del);card.append(row,textArea);card.addEventListener("click",()=>{state.subtitle.selectedId=segment.id;renderSubtitleSegments();});seek.addEventListener("click",event=>{event.stopPropagation();$("#subtitle-preview").currentTime=Number(segment.start)||0;});del.addEventListener("click",event=>{event.stopPropagation();state.subtitle.captions.segments=segments.filter(item=>item.id!==segment.id);state.subtitle.selectedId=null;renderSubtitleSegments();subtitleMarkDirty("Unsaved changes");});[start,end,textArea].forEach(input=>input.addEventListener("input",()=>{segment.start=Number(start.value);segment.end=Number(end.value);segment.text=textArea.value;subtitleMarkDirty("Unsaved changes");}));node.append(card);});renderSubtitleTimeline();}
  function enhanceSubtitleStudio() { const panel=$(".subtitle-workspace-panel");if(!panel||$("#subtitle-timeline"))return;const tabs=document.createElement("div");tabs.className="subtitle-inspector-tabs";tabs.innerHTML='<button type="button" class="active" data-subtitle-tab="captions">Captions</button><button type="button" data-subtitle-tab="style">Style</button><button type="button" data-subtitle-tab="position">Position</button>';const style=document.createElement("section");style.className="subtitle-tab-panel hidden";style.dataset.subtitlePanel="style";style.innerHTML='<h4>Style</h4><div class="subtitle-style-grid"><label>Font<select id="subtitle-font" class="text-input"><option>Arial</option><option>Segoe UI</option><option>Noto Sans</option></select></label><label>Size<input id="subtitle-font-size" class="text-input" type="number" min="8" max="96" value="42"></label><label>Text color<input id="subtitle-text-color" type="color" value="#ffffff"></label><label>Outline color<input id="subtitle-outline-color" type="color" value="#000000"></label><label>Outline<input id="subtitle-outline" class="text-input" type="number" min="0" max="8" value="3"></label><label>Shadow<input id="subtitle-shadow" class="text-input" type="number" min="0" max="8" value="1"></label></div><div class="subtitle-preset-row"><button type="button" data-preset="classic">Classic</button><button type="button" data-preset="bold">Bold</button><button type="button" data-preset="minimal">Minimal</button><button type="button" data-preset="cinematic">Cinematic</button><button type="button" data-preset="reset">Reset</button></div>';const position=document.createElement("section");position.className="subtitle-tab-panel hidden";position.dataset.subtitlePanel="position";position.innerHTML='<h4>Position</h4><div class="subtitle-position-row"><button type="button" data-align="7">Top</button><button type="button" data-align="5">Middle</button><button type="button" data-align="2" class="active">Bottom</button></div><label>Vertical margin<input id="subtitle-margin" class="text-input" type="number" min="0" max="300" value="70"></label><p class="helper">Position follows the displayed video safe area.</p>';const timeline=document.createElement("section");timeline.id="subtitle-timeline";timeline.className="subtitle-timeline";timeline.innerHTML='<div class="subtitle-timeline-toolbar"><strong>Timeline</strong><button type="button" id="subtitle-fit">Fit</button><label>Zoom <input id="subtitle-zoom" type="range" min="1" max="4" step=".25" value="1"></label><span id="subtitle-timeline-time">00:00 / 00:00</span></div><div class="subtitle-timeline-scroll"><div class="subtitle-timeline-canvas"><div id="subtitle-ruler" class="subtitle-ruler"></div><div class="subtitle-video-track">VIDEO</div><div id="subtitle-track" class="subtitle-track"></div></div></div>';panel.insertBefore(tabs,panel.firstChild);panel.append(style,position);$("#view-subtitle-studio .studio-shell").append(timeline);tabs.querySelectorAll("[data-subtitle-tab]").forEach(button=>button.addEventListener("click",()=>{tabs.querySelectorAll("button").forEach(item=>item.classList.toggle("active",item===button));panel.querySelectorAll("[data-subtitle-panel]").forEach(item=>item.classList.toggle("hidden",item.dataset.subtitlePanel!==button.dataset.subtitleTab));}));panel.querySelectorAll("input,select").forEach(input=>input.addEventListener("input",()=>{if(!state.subtitle)return;const old=state.subtitle.captions.style||{};state.subtitle.captions.style={...old,font_name:$("#subtitle-font").value,font_size:Number($("#subtitle-font-size").value),primary_color:$("#subtitle-text-color").value,outline_color:$("#subtitle-outline-color").value,outline:Number($("#subtitle-outline").value),shadow:Number($("#subtitle-shadow").value),margin_v:Number($("#subtitle-margin").value)};subtitleMarkDirty("Unsaved style changes");}));panel.querySelectorAll("[data-preset]").forEach(button=>button.addEventListener("click",()=>{const presets={classic:{font_size:42,bold:true,outline:3,shadow:1,margin_v:70},bold:{font_size:48,bold:true,outline:4,shadow:2,margin_v:80},minimal:{font_size:38,bold:false,outline:1,shadow:0,margin_v:60},cinematic:{font_size:44,bold:false,outline:2,shadow:3,margin_v:110},reset:{font_size:42,bold:true,outline:3,shadow:1,margin_v:70}};state.subtitle.captions.style={...(state.subtitle.captions.style||{}),...presets[button.dataset.preset]};subtitleMarkDirty("Unsaved style changes");}));panel.querySelectorAll("[data-align]").forEach(button=>button.addEventListener("click",()=>{state.subtitle.captions.style={...(state.subtitle.captions.style||{}),alignment:Number(button.dataset.align)};subtitleMarkDirty("Unsaved position changes");}));$("#subtitle-zoom").addEventListener("input",event=>{state.subtitle.zoom=Number(event.target.value);renderSubtitleTimeline();});$("#subtitle-fit").addEventListener("click",()=>{$("#subtitle-zoom").value=1;state.subtitle.zoom=1;renderSubtitleTimeline();});renderSubtitleTimeline();}
  function renderStudioShell(name) {
    const shell = document.querySelector(`#view-${name} .studio-shell`); if (!shell) return;
    const implemented = name === "subtitle-studio";
    if (!implemented) { shell.innerHTML = `<div class="studio-panel"><aside class="studio-media-panel"><span class="eyebrow">STUDIO STATUS</span><h3>Not implemented yet</h3><p>This route is prepared for a future studio. No functional controls are exposed.</p></aside></div>`; return; }
    shell.innerHTML = '<div class="subtitle-studio-grid"><aside class="subtitle-media-panel"><div class="studio-panel-heading"><span class="eyebrow">MEDIA</span><h3>Available clips</h3></div><label class="studio-search"><span class="sr-only">Search media</span><input id="subtitle-media-search" class="text-input" type="search" placeholder="Search clips"></label><div id="subtitle-project-list" class="subtitle-project-list"></div></aside><section class="subtitle-preview-panel"><div class="subtitle-preview-stage"><video id="subtitle-preview" preload="metadata" playsinline></video><div id="subtitle-overlay" class="subtitle-overlay"></div><div id="subtitle-preview-state" class="subtitle-preview-state">Select a clip to preview.</div></div><div class="subtitle-preview-controls"><button id="subtitle-play" class="inspector-secondary" type="button">Play</button><button id="subtitle-replay" class="inspector-secondary" type="button">Replay</button><span id="subtitle-time">00:00 / 00:00</span><input id="subtitle-seek" type="range" min="0" max="1" step=".01" value="0" aria-label="Seek preview"></div></section><aside class="subtitle-workspace-panel"><span class="eyebrow violet">SUBTITLE WORKSPACE</span><h3 id="subtitle-selected-name">No clip selected</h3><div id="subtitle-readiness" class="subtitle-readiness">Checking subtitle readiness…</div><div id="subtitle-caption-status" class="subtitle-caption-status">Select an asset to inspect captions.</div><div class="subtitle-actions"><select id="subtitle-language" class="text-input" aria-label="Subtitle language"><option value="auto">Auto Detect</option><option value="en">English</option><option value="hi">Hindi</option><option value="es">Spanish</option><option value="fr">French</option></select><button id="subtitle-generate" class="primary-button compact" type="button">Generate automatic subtitles</button><button id="subtitle-add" class="inspector-secondary" type="button">Add manual subtitle</button><button id="subtitle-clear" class="inspector-secondary danger" type="button">Clear all</button></div><div id="subtitle-segments" class="subtitle-segments"></div><div id="subtitle-save-status" class="subtitle-save-status">No unsaved changes</div><button id="subtitle-save" class="primary-button compact" type="button">Save changes</button></aside></div>';
    state.previewObserver?.disconnect();
    renderSubtitleInventory(); wireSubtitlePreview(); loadSubtitleReadiness(); enhanceSubtitleStudio();
    configureSubtitleWorkspace();
  }

  function renderSubtitleInventory() { const list=$("#subtitle-project-list"); if(!list)return; if(state.mediaInventoryLoading&&!state.mediaInventoryLoaded){list.innerHTML='<div class="studio-empty">Loading available media…</div>';return;} if(state.mediaInventoryError&&!state.mediaInventory.length){list.innerHTML=`<div class="studio-empty">Media inventory unavailable. <button type="button" class="text-button" id="subtitle-retry-inventory">Retry</button><small>${escape(state.mediaInventoryError)}</small></div>`; $("#subtitle-retry-inventory")?.addEventListener("click",loadStudioInventory);return;} const query=( $("#subtitle-media-search")?.value || "").toLowerCase(); const projects=state.mediaInventory.map((p)=>({...p,assets:p.assets.filter((a)=>!query||`${a.display_name} ${a.filename}`.toLowerCase().includes(query))})).filter((p)=>p.assets.length); list.innerHTML=projects.length?projects.map((p)=>`<section class="subtitle-project"><h4>${escape(p.display_name)}<small>${p.assets.length} clip${p.assets.length===1?"":"s"}</small></h4>${p.assets.map((a)=>`<button type="button" class="subtitle-asset${a.asset_id===state.selectedAssetId?" selected":""}" data-subtitle-asset="${escape(a.asset_id)}" data-subtitle-project="${escape(p.project_id)}"><span class="subtitle-thumb">${a.thumbnail_url?`<img src="${escape(a.thumbnail_url)}" alt="">`:"▣"}</span><span><strong>${escape(a.display_name)}</strong><small>${escape(a.asset_kind)} · ${formatTime(a.duration)}</small></span></button>`).join("")}</section>`).join(""): '<div class="studio-empty">No available media found.</div>'; $$('[data-subtitle-asset]').forEach((b)=>b.addEventListener("click",()=>selectSubtitleAsset(b.dataset.subtitleProject,b.dataset.subtitleAsset))); $("#subtitle-media-search")?.addEventListener("input",renderSubtitleInventory); }
  function selectSubtitleAsset(projectId, assetId) { state.selectedProjectId=projectId; state.selectedAssetId=assetId; state.selectedClipId=assetId; localStorage.setItem("clipping-studio.selected-project",projectId); localStorage.setItem("clipping-studio.selected-asset",assetId); renderSubtitleInventory(); loadSubtitleAsset(projectId,assetId); }
  async function loadSubtitleAsset(projectId, assetId) { const request=++state.studioRequest, video=$("#subtitle-preview"), status=$("#subtitle-preview-state"); if(video){video.pause();video.removeAttribute("src");video.load();} text("#subtitle-selected-name","Loading selected clip…"); text("#subtitle-caption-status","Loading media details…"); try{const detail=await api(`/api/studios/projects/${encodeURIComponent(projectId)}/assets/${encodeURIComponent(assetId)}`), subtitles=await api(`/api/studios/projects/${encodeURIComponent(projectId)}/assets/${encodeURIComponent(assetId)}/subtitles`); if(request!==state.studioRequest)return; state.previewObserver?.disconnect(); if(state.subtitle?.shortcut) window.removeEventListener("keydown",state.subtitle.shortcut); state.subtitle={asset:detail.asset,revision:subtitles.revision,captions:subtitles.captions,dirty:false,history:{undo:[],redo:[]},selectedIds:[]}; video.src=detail.asset.media_url; video.load(); text("#subtitle-selected-name",`${detail.asset.display_name} · ${formatTime(detail.asset.duration)}`); text("#subtitle-caption-status",detail.asset.caption_burn_in==="burned"?"Warning: this asset already contains burned-in captions; duplicate overlays may be visible.":detail.subtitle?.caption_url?"Existing subtitle sidecar available.":"No subtitle sidecar is available."); status?.classList.add("hidden"); renderSubtitleSegments();}catch(error){if(request!==state.studioRequest)return; text("#subtitle-preview-state",`Media unavailable: ${error.message}`); text("#subtitle-caption-status","Unable to inspect subtitle metadata.");}}
  function renderSubtitleSegments(){const node=$("#subtitle-segments"),segments=state.subtitle?.captions?.segments||[]; if(!node)return; node.innerHTML=segments.length?segments.map((s)=>`<article class="subtitle-segment-card" data-segment-id="${escape(s.id)}"><div class="subtitle-segment-times"><input class="text-input segment-start" type="number" min="0" step=".01" value="${s.start}" aria-label="Start time"><input class="text-input segment-end" type="number" min="0" step=".01" value="${s.end}" aria-label="End time"><button class="text-button segment-seek" type="button">Seek</button><button class="text-button danger segment-delete" type="button">Delete</button></div><textarea class="text-input segment-text" rows="2" aria-label="Subtitle text">${escape(s.text)}</textarea></article>`).join(""):'<p class="helper">No subtitle segments yet. Add one manually or generate automatic subtitles.</p>'; node.querySelectorAll(".subtitle-segment-card").forEach((card)=>{const id=card.dataset.segmentId,segment=segments.find((item)=>item.id===id);card.querySelector(".segment-seek").addEventListener("click",()=>{$("#subtitle-preview").currentTime=Number(segment.start)||0;});card.querySelector(".segment-delete").addEventListener("click",()=>{state.subtitle.captions.segments=segments.filter((item)=>item.id!==id);state.subtitle.dirty=true;renderSubtitleSegments();updateSubtitleOverlay();});[".segment-start",".segment-end",".segment-text"].forEach((selector)=>card.querySelector(selector).addEventListener("input",()=>{segment.start=Number(card.querySelector(".segment-start").value);segment.end=Number(card.querySelector(".segment-end").value);segment.text=card.querySelector(".segment-text").value;state.subtitle.dirty=true;updateSubtitleOverlay();text("#subtitle-save-status","Unsaved changes");}));});}
  function updateSubtitleOverlay(){const video=$("#subtitle-preview"),overlay=$("#subtitle-overlay"),segments=state.subtitle?.captions?.segments||[];if(!video||!overlay)return;const active=segments.find((s)=>video.currentTime>=Number(s.start)&&video.currentTime<=Number(s.end)&&String(s.text||"").trim());overlay.textContent=active?active.text:"";}
  function wireSubtitlePreview(){const video=$("#subtitle-preview"),play=$("#subtitle-play"),replay=$("#subtitle-replay"),seek=$("#subtitle-seek");if(!video||video.dataset.wired)return;video.dataset.wired="1";play.addEventListener("click",()=>video.paused?video.play():video.pause());replay.addEventListener("click",()=>{video.currentTime=0;video.play();});video.addEventListener("play",()=>text("#subtitle-play","Pause"));video.addEventListener("pause",()=>text("#subtitle-play","Play"));video.addEventListener("timeupdate",()=>{text("#subtitle-time",`${formatTime(video.currentTime)} / ${formatTime(video.duration)}`);if(video.duration)seek.value=video.currentTime/video.duration;updateSubtitleOverlay();});video.addEventListener("loadedmetadata",()=>{seek.max=video.duration||1;text("#subtitle-time",`00:00 / ${formatTime(video.duration)}`);});video.addEventListener("error",()=>text("#subtitle-preview-state","The selected media could not be loaded."));seek.addEventListener("input",()=>{if(video.duration)video.currentTime=Number(seek.value)*video.duration;updateSubtitleOverlay();});$("#subtitle-add")?.addEventListener("click",addManualSubtitle);$("#subtitle-save")?.addEventListener("click",saveSubtitleState);$("#subtitle-clear")?.addEventListener("click",()=>{if(state.subtitle){state.subtitle.captions.segments=[];state.subtitle.dirty=true;renderSubtitleSegments();updateSubtitleOverlay();}});$("#subtitle-generate")?.addEventListener("click",startSubtitleGeneration);}
  function addManualSubtitle(){if(!state.subtitle)return;const video=$("#subtitle-preview"),start=Math.max(0,Number(video.currentTime)||0),duration=Number(video.duration)||Number(state.subtitle.asset.duration)||1,end=Math.min(duration,start+2);if(end<=start)return;text("#subtitle-save-status","Unsaved changes");state.subtitle.captions.segments.push({id:crypto.randomUUID?crypto.randomUUID():`manual-${Date.now()}`,start:Number(start.toFixed(3)),end:Number(end.toFixed(3)),text:"",origin:"manual",coordinate_space:"asset-relative"});state.subtitle.captions.segments.sort((a,b)=>a.start-b.start);state.subtitle.dirty=true;renderSubtitleSegments();}
  async function saveSubtitleState(){if(!state.subtitle||!state.subtitle.dirty)return;const button=$("#subtitle-save");button.disabled=true;text("#subtitle-save-status","Saving…");try{const data=await api(`/api/studios/projects/${encodeURIComponent(state.selectedProjectId)}/assets/${encodeURIComponent(state.selectedAssetId)}/subtitles`,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision:state.subtitle.revision,segments:state.subtitle.captions.segments,coordinate_space:"asset-relative"})});state.subtitle.revision=data.revision;state.subtitle.captions=data.captions;state.subtitle.dirty=false;text("#subtitle-save-status","Saved");renderSubtitleSegments();}catch(error){text("#subtitle-save-status",`Save failed: ${error.message}`);}finally{button.disabled=false;}}
  async function startSubtitleGeneration(){if(!state.subtitle)return;const language=$("#subtitle-language").value;const run=()=>runSubtitleGeneration(language);if((state.subtitle.captions.segments||[]).length){confirmAction("Replace existing subtitles?",run,{title:"Replace subtitles",details:"Existing manual or edited subtitles will be replaced only after the new transcription is successfully applied."});}else run();}
  async function runSubtitleGeneration(language){try{const response=await api(`/api/studios/projects/${encodeURIComponent(state.selectedProjectId)}/assets/${encodeURIComponent(state.selectedAssetId)}/transcription`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({language,confirm_replace:true})});const id=response.job.id;text("#subtitle-caption-status","Transcription queued…");const poll=setInterval(async()=>{try{const job=await api(`/api/studios/transcription/${id}`);if(job.status==="completed"){clearInterval(poll);const applied=await api(`/api/studios/transcription/${id}/apply`,{method:"POST"});state.subtitle.revision=applied.revision;state.subtitle.captions=applied.captions;state.subtitle.dirty=false;renderSubtitleSegments();text("#subtitle-caption-status","Automatic subtitles applied.");}else if(job.status==="failed"){clearInterval(poll);text("#subtitle-caption-status",`Transcription failed: ${job.error}`);}}catch(error){clearInterval(poll);text("#subtitle-caption-status",`Transcription status failed: ${error.message}`);}},700);}catch(error){text("#subtitle-caption-status",error.message);}}
  async function loadSubtitleReadiness(){try{const ready=await api("/api/transcription/readiness");text("#subtitle-readiness",ready.runtime_validated?`Whisper ready · ${ready.language} · ${ready.configuration.executable_source} assets`:`Whisper unavailable: ${ready.reason||"configuration required"}`);}catch(error){text("#subtitle-readiness",`Readiness unavailable: ${error.message}`);}}
  async function loadStudioInventory(){ const request=(state.inventoryRequest||0)+1; state.inventoryRequest=request; state.mediaInventoryLoading=true; state.mediaInventoryError=null; renderSubtitleInventory(); diag("media",`loading inventory request ${request}`); try{const data=await Promise.race([api("/api/studios/media"),new Promise((_,reject)=>setTimeout(()=>reject(new Error("Media inventory request timed out. Retry.")),10000))]); if(request!==state.inventoryRequest)return; const next=Array.isArray(data.projects)?data.projects:[]; state.mediaInventory=next; state.mediaInventoryLoaded=true; state.mediaInventoryLoading=false; diag("media",`inventory ready: ${next.length} projects, ${next.reduce((total,project)=>total+(project.assets||[]).length,0)} assets`); if(state.selectedAssetId&&!next.some((p)=>p.assets.some((a)=>a.asset_id===state.selectedAssetId))){state.selectedAssetId=null;state.selectedProjectId=null;localStorage.removeItem("clipping-studio.selected-project");localStorage.removeItem("clipping-studio.selected-asset");} if(location.hash==="#subtitle-studio"&&!state.subtitle)renderStudioShell("subtitle-studio"); else renderSubtitleInventory();}catch(error){if(request!==state.inventoryRequest)return; state.mediaInventoryLoading=false; state.mediaInventoryError=error.message; diag("media",`inventory failed: ${error.message}`); renderSubtitleInventory(); text("#subtitle-caption-status",`Media inventory unavailable: ${error.message}`);}}

  function rememberJob(id) { state.jobId = id; localStorage.setItem("clipping-studio.latest-job", id); diag("job", id); }
  function stopPolling() { if (state.polling) clearInterval(state.polling); state.polling = null; }
  function showError(message) { text("#error-box", message); $("#error-box")?.classList.remove("hidden"); diag("error", message); }
  function clearError() { $("#error-box")?.classList.add("hidden"); diag("error", "none"); }

  function renderProjects() {
    const jobs = [...state.jobs].sort((a, b) => String(b.updated_at || b.created_at).localeCompare(String(a.updated_at || a.created_at)));
    const recent = jobs.slice(0, 6).map((job) => `<button class="project-row" data-open-job="${job.id}"><span><strong>${escape(job.source?.filename || `Project ${job.id.slice(0, 8)}`)}</strong><small>${escape(statusLabel(job))} · ${job.clips?.length || 0} clips</small></span><span>→</span></button>`).join("") || '<div class="activity-empty">No saved projects yet.</div>';
    html("#dashboard-projects", recent);
    $$(".project-row strong").forEach((node) => { node.style.color = "var(--text)"; });
    html("#library-projects", jobs.map((job) => `<article class="library-card"><span class="eyebrow">${escape(job.status)}</span><h3>${escape(job.source?.filename || `Project ${job.id.slice(0, 8)}`)}</h3><p>${job.clips?.length || 0} clips · ${escape(job.detection?.mode || job.source?.mode || "local")}</p><button class="text-button" data-open-job="${job.id}">Open project →</button>${["interrupted","failed","cancelled"].includes(job.status) ? `<button class="text-button" data-retry-job="${job.id}">Retry</button>` : ""}</article>`).join("") || '<div class="activity-empty">No projects found.</div>');
    $$('[data-open-job]').forEach((button) => button.addEventListener("click", () => openJob(button.dataset.openJob)));
    $$('[data-retry-job]').forEach((button) => button.addEventListener("click", () => retryJob(button.dataset.retryJob)));
    jobs.forEach((job) => {
      const card = $(`#library-projects [data-open-job="${job.id}"]`)?.closest(".library-card");
      (job.clips || []).filter((clip) => clip.trash_item_id).forEach((clip) => {
        const row = document.createElement("div"); row.className = "library-clip-row";
        const label = document.createElement("span"); label.textContent = `${clip.filename} · ${Number(clip.duration || 0).toFixed(1)} sec`;
        const button = document.createElement("button"); button.className = "text-button"; button.type = "button"; button.textContent = "Move to Trash"; button.addEventListener("click", () => moveToTrash(clip.trash_item_id));
        row.append(label, button); card?.insertBefore(row, card.querySelector("[data-open-job]"));
      });
      if (card) {
        const heading = card.querySelector("h3"); if (heading && job.project_display_name) heading.textContent = job.project_display_name;
        const rename = document.createElement("button"); rename.className = "text-button"; rename.type = "button"; rename.textContent = "Rename Project"; rename.addEventListener("click", () => renameProject(job)); card.append(rename);
        if (job.project_output_relative) { const folder = document.createElement("button"); folder.className = "text-button"; folder.type = "button"; folder.textContent = "Open Output Folder"; folder.addEventListener("click", () => openOutputFolder(job)); card.append(folder); }
        const capability = job.project_deletion || { allowed: false, reason: "Project ownership could not be validated safely" };
        const button = document.createElement("button"); button.className = "text-button danger-button"; button.type = "button"; button.innerHTML = "<span aria-hidden=\"true\">🗑</span> Delete Project"; button.disabled = !capability.allowed || !job.project_id; button.title = capability.reason;
        button.setAttribute("aria-label", button.disabled ? `Delete Project unavailable: ${capability.reason}` : "Delete Project");
        button.addEventListener("click", () => deleteProject(job)); card.append(button);
        if (button.disabled) { const note = document.createElement("small"); note.className = "project-delete-note"; note.textContent = capability.reason; card.append(note); }
      }
    });
  }

  function renderVideos(videos) {
    html("#library-videos", videos.map((video) => `<article class="library-card"><span class="eyebrow">MANAGED VIDEO</span><h3>${escape(video.filename)}</h3><p>${video.duration.toFixed(1)} sec · ${video.width}×${video.height}</p><button class="text-button" data-use-video="${video.id}">Use for Shorts →</button></article>`).join("") || '<div class="activity-empty">No managed videos found.</div>');
    html("#existing-input", videos.length ? videos.map((video) => `<option value="${video.id}">${escape(video.filename)} · ${video.duration.toFixed(1)}s</option>`).join("") : '<option value="">No managed videos</option>');
    $$('[data-use-video]').forEach((button) => button.addEventListener("click", () => { state.mode = "existing"; switchSourceMode(); $("#existing-input").value = button.dataset.useVideo; showView("generator"); }));
  }

  function renderEditor(clips) {
    const preservedId = state.selectedClipId;
    state.clips = (clips || []).filter((clip) => clip && !clip.trashed && clip.media_url);
    const restoredIndex = preservedId ? state.clips.findIndex((clip) => clip.clip_id === preservedId) : -1;
    state.selectedClip = restoredIndex >= 0 ? restoredIndex : 0;
    state.selectedClipId = state.clips[state.selectedClip]?.clip_id || null;
    state.selectedProjectId = state.jobId;
    $("#editor-empty")?.classList.toggle("hidden", Boolean(state.clips.length));
    $("#gallery")?.classList.toggle("hidden", true);
    if ($("#gallery")) $("#gallery").style.display = "none";
    $("#export-edits")?.classList.add("hidden");
    text("#editor-status", state.clips.length ? `${state.clips.length} clips ready` : "No project selected");
    html("#gallery", state.clips.map((clip, index) => {
      const media = clip.display_media_url || clip.media_url;
      const track = clip.caption_url && !clip.captioned_media_url ? `<track kind="subtitles" srclang="hi" label="Hindi / English" src="${clip.caption_url}" default>` : "";
      return `<article class="clip-card"><video controls preload="metadata" src="${media}" data-clean="${clip.media_url}" data-captioned="${clip.captioned_media_url || ""}">${track}</video><div class="clip-info"><strong>${escape(clip.title || clip.filename)}</strong><span>${Number(clip.duration || 0).toFixed(1)} sec · score ${clip.score ?? "—"}</span><span class="caption-status">${clip.caption_available ? `Captions ready <button class="caption-toggle" data-index="${index}">On</button>` : "Captions unavailable"}</span>${clip.transcript_snippet ? `<p>${escape(clip.transcript_snippet)}</p>` : ""}<div class="edit-row"><label>Start<input class="boundary" data-index="${index}" data-field="start" type="number" step=".1" value="${clip.start}"></label><label>End<input class="boundary" data-index="${index}" data-field="end" type="number" step=".1" value="${(clip.start + clip.duration).toFixed(3)}"></label></div><a class="download-link" href="${clip.media_url}" download>Clean MP4</a>${clip.captioned_media_url ? `<a class="download-link" href="${clip.captioned_media_url}" download>Captioned MP4</a>` : ""}${clip.caption_url ? `<a class="download-link" href="${clip.caption_url}" download>VTT</a>` : ""}<button class="caption-button" data-caption="${escape(clip.filename)}">Generate captions</button></div></article>`;
    }).join(""));
    $$(".clip-card").forEach((card, index) => {
      const clip = state.clips[index];
      const status = document.createElement("span");
      status.className = "framing-status";
      const speakerEvidence = clip.active_speaker_evidence;
      status.textContent = clip.tracking_applied
        ? `Face-aware Smart Reframe — ${clip.face_samples || 0} sampled face frames${speakerEvidence?.available ? "" : "; active-speaker evidence unavailable"}`
        : clip.framing_fallback
        ? "Smart Reframe unavailable — center crop used"
        : "Standard center crop";
      card.querySelector(".clip-info")?.prepend(status);
      card.querySelectorAll(".boundary").forEach((input) => input.addEventListener("input", () => {
        const video = card.querySelector("video");
        if (video && input.dataset.field === "start") video.currentTime = Math.max(0, Number(input.value) - Number(clip.start || 0));
      }));
      const rename = document.createElement("button"); rename.className = "caption-button"; rename.type = "button"; rename.textContent = "Rename clip"; rename.addEventListener("click", () => renameClip(clip)); card.querySelector(".clip-info")?.append(rename);
    });
    $$(".caption-toggle").forEach((button) => button.addEventListener("click", () => toggleCaptions(button)));
    $$('[data-caption]').forEach((button) => button.addEventListener("click", () => exportCaptions(button.dataset.caption, button)));
    $$(".clip-card").forEach((card, index) => { const id = state.clips[index]?.trash_item_id; if (id) { const button = document.createElement("button"); button.className = "caption-button"; button.textContent = "Move to Trash"; button.addEventListener("click", () => moveToTrash(id)); card.querySelector(".clip-info")?.append(button); } card.addEventListener("click", (event) => { if (!event.target.closest("button,a,input")) { state.selectedClip = index; renderEditorWorkspace(); } }); });
    renderEditorWorkspace();
  }

  function ensureEditorWorkspace() {
    if ($("#editor-workspace")) return;
    const gallery = $("#gallery"); if (!gallery) return;
    const panel = document.createElement("section"); panel.id = "editor-workspace"; panel.className = "surface-panel editor-workspace";
    panel.innerHTML = '<header class="editor-workspace-head"><div class="editor-context"><span class="eyebrow violet">CLIPPING STUDIO / CLIP EDITOR</span><h3 id="editor-selected-name">Choose a clip</h3><small id="editor-time-label">Select a project clip to begin.</small></div><div class="editor-toolbar-actions"><span id="editor-save-status" class="editor-save-status">Ready</span><button class="primary-button compact" id="editor-export-selected" type="button">Export</button></div></header><aside class="editor-media-rail"><div class="editor-project-context"><span class="eyebrow">PROJECT</span><div id="editor-project-card" class="editor-project-card"></div><label id="editor-project-select-wrap" class="editor-project-select-wrap hidden">Switch project<select id="editor-project-select" aria-label="Switch project"></select></label></div><div class="editor-clips-heading"><h4>Clips</h4><span id="editor-clip-count">0</span></div><div id="editor-clip-list" class="editor-clip-list"></div><div id="editor-clip-empty" class="editor-empty-state">No available clips in this project.</div></aside><section class="editor-preview-stage"><div class="editor-preview-frame"><video id="editor-preview" class="editor-preview" preload="metadata"></video><div id="editor-caption-overlay" class="caption-preview-overlay" aria-live="polite"></div><div id="editor-preview-state" class="editor-preview-state hidden" role="status"></div></div><div class="editor-preview-toolbar"><button id="editor-play-toggle" class="editor-playback-button" type="button" aria-label="Play preview">Play</button><button id="editor-replay" class="editor-playback-button" type="button">Replay</button><span id="editor-time-display" class="editor-time-display">00:00 / 00:00</span><span class="editor-preview-spacer"></span><span id="editor-preview-name" class="editor-preview-name">No clip selected</span></div></section><aside class="editor-inspector"><nav class="editor-inspector-tabs" role="tablist" aria-label="Editor tools">{tabs}</nav><section class="editor-inspector-panel" id="editor-inspector-panel" role="tabpanel"></section></aside><section class="editor-timeline"><div class="editor-timeline-heading"><strong>Timeline</strong><span id="editor-range-label">0.00s selected</span></div><div class="timeline-ruler"><span>0s</span><span id="editor-ruler-end">0s</span></div><div class="editor-timeline-track"><span id="editor-trim-region" class="editor-trim-region"></span><span id="editor-playhead-mark" class="editor-playhead-mark"></span><div id="editor-timeline-clip" class="editor-timeline-clip"></div></div><div id="editor-caption-track" class="editor-caption-track" aria-label="Caption track"></div><div class="editor-trim-row"><label>In <input id="editor-start" type="number" step=".01"></label><label>Out <input id="editor-end" type="number" step=".01"></label><span id="editor-caption-state">Captions unavailable</span></div><input id="editor-start-handle" type="range" min="0" max="1" step=".01" value="0" aria-label="Timeline start"><input id="editor-end-handle" type="range" min="0" max="1" step=".01" value="1" aria-label="Timeline end"><input id="editor-playhead" type="range" min="0" max="1" step=".01" value="0" aria-label="Timeline playhead"></section>';
    const inspectorTabs = ["trim", "captions", "layout", "audio", "export"];
    panel.querySelector(".editor-inspector-tabs").innerHTML = inspectorTabs.map((name) => `<button type="button" role="tab" id="inspector-tab-${name}" aria-controls="inspector-panel-${name}" aria-selected="${state.inspectorTab === name}" tabindex="${state.inspectorTab === name ? 0 : -1}" class="editor-inspector-tab${state.inspectorTab === name ? " active" : ""}" data-inspector-tab="${name}">${name[0].toUpperCase() + name.slice(1)}</button>`).join("");
    panel.querySelector("#editor-inspector-panel").innerHTML = '<section class="inspector-section" id="inspector-panel-trim" role="tabpanel" aria-labelledby="inspector-tab-trim"><h4>Trim</h4><p class="inspector-note">Boundaries are source-relative. Preview time remains clip-relative.</p><p id="editor-original-duration" class="inspector-readout">Original clip: —</p><div class="editor-trim-row"><label>Start (source sec)<input id="editor-inspector-start" type="number" step=".01"></label><label>End (source sec)<input id="editor-inspector-end" type="number" step=".01"></label></div><p id="editor-trim-duration" class="inspector-readout">Selected duration: —</p><p id="editor-playback-time" class="inspector-note">Playback: 00:00</p><button id="editor-reset-trim" class="inspector-secondary" type="button">Reset to original clip</button><p id="editor-trim-feedback" class="inspector-feedback" aria-live="polite"></p></section><section class="inspector-section" id="inspector-panel-captions" role="tabpanel" aria-labelledby="inspector-tab-captions" hidden><h4>Captions</h4><p id="editor-caption-detail" class="inspector-note"></p><div class="caption-segment-list" id="editor-caption-list" aria-label="Caption segments"></div><button id="editor-caption-load-transcript" class="inspector-secondary" type="button" hidden>Load automatic transcript captions</button><button id="editor-caption-add" class="inspector-secondary" type="button">Add caption segment</button><div class="caption-editor"><label>Caption text<textarea id="editor-caption-text" rows="3" placeholder="Type a caption"></textarea></label><div class="caption-time-row"><label>Start (clip sec)<input id="editor-caption-start" type="number" min="0" step=".01"></label><label>End (clip sec)<input id="editor-caption-end" type="number" min=".01" step=".01"></label></div><label>Style<select id="editor-caption-style" aria-label="Caption style"><option value="classic">Classic</option><option value="bold">Bold</option><option value="minimal">Minimal</option></select></label><div class="inspector-action-row"><button id="editor-caption-save-segment" class="inspector-secondary" type="button">Apply segment</button><button id="editor-caption-remove" class="inspector-secondary danger" type="button">Remove</button></div><button id="editor-caption-apply" class="primary-button compact" type="button">Save &amp; burn captions</button><p id="editor-caption-feedback" class="inspector-feedback" aria-live="polite">Edits are local until saved.</p></div></section><section class="inspector-section" id="inspector-panel-layout" role="tabpanel" aria-labelledby="inspector-tab-layout" hidden><h4>Layout</h4><p class="inspector-note">Layout changes are rendered on export; the preview remains the current video.</p><div class="layout-choice-list"><label class="layout-choice"><input type="radio" name="editor-layout" value="solo_focus"><span><strong>Solo Focus</strong><small>Portrait crop focused on one subject.</small></span></label><label class="layout-choice"><input type="radio" name="editor-layout" value="dual_stacked"><span><strong>Dual Stacked</strong><small>Two subjects in vertically stacked panels.</small></span></label><label class="layout-choice"><input type="radio" name="editor-layout" value="side_by_side"><span><strong>Side by Side</strong><small>Two portrait panels in one frame.</small></span></label><label class="layout-choice"><input type="radio" name="editor-layout" value="caption_safe"><span><strong>Caption Safe</strong><small>Portrait framing with caption-safe intent.</small></span></label></div><p id="editor-layout-feedback" class="inspector-feedback" aria-live="polite"></p></section><section class="inspector-section" id="inspector-panel-audio" role="tabpanel" aria-labelledby="inspector-tab-audio" hidden><h4>Audio</h4><p id="editor-audio-status" class="inspector-readout">Audio status is not available until media metadata loads.</p><p class="inspector-note">Volume and mute editing are not supported. Source audio is preserved during export.</p></section><section class="inspector-section" id="inspector-panel-export" role="tabpanel" aria-labelledby="inspector-tab-export" hidden><h4>Export</h4><dl class="export-summary"><dt>Project</dt><dd id="editor-export-project">—</dd><dt>Selected clip</dt><dd id="editor-export-clip">—</dd><dt>Duration</dt><dd id="editor-export-duration">—</dd><dt>Layout</dt><dd id="editor-export-layout">Solo Focus</dd><dt>Captions</dt><dd id="editor-export-captions">Off</dd><dt>Output</dt><dd>Versioned MP4 · H.264/AAC</dd></dl><p id="editor-export-status" class="inspector-feedback" aria-live="polite">Ready to export selected clip.</p></section>';
    gallery.classList.add("hidden");
    panel.classList.add("editor-workspace-ready");
    gallery.parentNode.insertBefore(panel, gallery);
    $("#editor-export-selected").addEventListener("click", exportEdits);
    $("#editor-play-toggle").addEventListener("click", () => { const video = $("#editor-preview"); if (!video) return; if (video.paused) { syncEditorPreview(); video.play().catch(() => showError("Preview playback could not start.")); $("#editor-play-toggle").textContent = "Pause"; } else { video.pause(); $("#editor-play-toggle").textContent = "Play"; } });
    $("#editor-replay").addEventListener("click", () => { const video = $("#editor-preview"); if (!video) return; syncEditorPreview(); video.play().catch(() => showError("Preview playback could not start.")); $("#editor-play-toggle").textContent = "Pause"; });
    $("#editor-project-select").addEventListener("change", async (event) => { const previous=state.jobId; state.jobId=event.target.value; state.selectedProjectId=event.target.value; state.selectedClipId=null; state.selectedClip=0; text("#editor-save-status","Loading project…"); try{const {job}=await api(`/api/jobs/${encodeURIComponent(event.target.value)}`);completeJob(job,false);text("#editor-save-status","Project loaded");}catch(error){state.jobId=previous;showError(error.message);text("#editor-save-status","Project unavailable");} });
    $("#editor-clip-list").addEventListener("click", (event) => { const button = event.target.closest("[data-editor-clip]"); if (!button) return; selectEditorClip(button.dataset.editorClip); });
    panel.querySelectorAll("[data-inspector-tab]").forEach((button) => button.addEventListener("click", () => setInspectorTab(button.dataset.inspectorTab)));
    panel.querySelector(".editor-inspector-tabs").addEventListener("keydown", (event) => { if(!["ArrowLeft","ArrowRight","Home","End"].includes(event.key))return;event.preventDefault();const tabs=[...panel.querySelectorAll("[data-inspector-tab]")],current=tabs.indexOf(document.activeElement);const next=event.key==="Home"?0:event.key==="End"?tabs.length-1:(current+(event.key==="ArrowRight"?1:-1)+tabs.length)%tabs.length;tabs[next].focus();setInspectorTab(tabs[next].dataset.inspectorTab); });
    $("#editor-start").addEventListener("input", () => updateEditorRange("start")); $("#editor-end").addEventListener("input", () => updateEditorRange("end"));
    $("#editor-inspector-start").addEventListener("change", () => { $("#editor-start").value = $("#editor-inspector-start").value; updateEditorRange("start"); });
    $("#editor-inspector-end").addEventListener("change", () => { $("#editor-end").value = $("#editor-inspector-end").value; updateEditorRange("end"); });
    $("#editor-reset-trim").addEventListener("click", () => { const clip = state.clips[state.selectedClip]; if (!clip) return; $("#editor-start").value = Number(clip.start || 0); $("#editor-end").value = Number(clip.start || 0) + Number(clip.duration || 0); updateEditorRange("start"); text("#editor-trim-feedback", "Trim reset to the original clip boundaries."); });
    $("#editor-playhead").addEventListener("input", () => { const video = $("#editor-preview"); const clip = state.clips[state.selectedClip]; if (video && clip) video.currentTime = Number($("#editor-start").value) - Number(clip.start || 0) + Number($("#editor-playhead").value); });
    $("#editor-preview").addEventListener("error", () => showError("Selected clip preview could not be loaded. Check that the clip is still available."));
    $("#editor-preview").addEventListener("timeupdate", () => { const video=$("#editor-preview"),clip=state.clips[state.selectedClip];if(!video||!clip)return;const start=Math.max(0,Number($("#editor-start").value)-Number(clip.start||0)),end=Math.max(start,Number($("#editor-end").value)-Number(clip.start||0));if(video.currentTime<start)video.currentTime=start;if(video.currentTime>=end){video.pause();video.currentTime=start;$("#editor-play-toggle").textContent="Play";}$("#editor-playhead").value=Math.max(0,video.currentTime-start);text("#editor-time-display",`${formatTime(Math.max(0,video.currentTime-start))} / ${formatTime(Math.max(0,end-start))}`);text("#editor-playback-time",`Playback: ${formatTime(Math.max(0,video.currentTime-start))} clip-relative`);updateCaptionOverlay();});
    $("#editor-preview").addEventListener("loadedmetadata", () => { const video=$("#editor-preview");text("#editor-audio-status",Number.isFinite(video.duration)?`Preview loaded ? ${formatTime(video.duration)} media duration. Source audio is preserved.`:"Preview loaded. Source audio is preserved."); });
    $("#editor-start-handle").addEventListener("input", () => { const end = Number($("#editor-end").value); const value = Math.min(Number($("#editor-start-handle").value), end - 0.01); $("#editor-start").value = Math.max(0, value); updateEditorRange("start"); });
    $("#editor-end-handle").addEventListener("input", () => { const start = Number($("#editor-start").value); const value = Math.max(Number($("#editor-end-handle").value), start + 0.01); $("#editor-end").value = value; updateEditorRange("end"); });
    $("#editor-caption-add").addEventListener("click", addCaptionDraft);
    $("#editor-caption-load-transcript").addEventListener("click", loadTranscriptCaptions);
    $("#editor-caption-save-segment").addEventListener("click", updateCaptionDraft);
    $("#editor-caption-remove").addEventListener("click", removeCaptionDraft);
    $("#editor-caption-text").addEventListener("input", stageCaptionDraft);
    $("#editor-caption-start").addEventListener("input", stageCaptionDraft);
    $("#editor-caption-end").addEventListener("input", stageCaptionDraft);
    $("#editor-caption-style").addEventListener("change", stageCaptionDraft);
    $("#editor-caption-apply").addEventListener("click", applyCaptionEdit);
    $("#editor-caption-list").addEventListener("click", (event) => { const button=event.target.closest("[data-caption-index]"); if(!button)return; const clip=state.clips[state.selectedClip]; if(!clip)return; const draft=getCaptionDraft(clip); draft.selectedIndex=Number(button.dataset.captionIndex); renderCaptionDraft(clip,draft); });
    panel.querySelectorAll('input[name="editor-layout"]').forEach((radio) => radio.addEventListener("change", () => { const clip = state.clips[state.selectedClip]; if (clip) { clip.editor_layout_mode = radio.value; updateExportSummary(); text("#editor-layout-feedback", "Layout selected. It will be applied when you export."); } }));
  }
  function syncEditorPreview() { const clip=state.clips[state.selectedClip],video=$("#editor-preview");if(!clip||!video)return;const start=Number($("#editor-start").value),end=Number($("#editor-end").value),sourceStart=Number(clip.start||0),duration=Number(clip.duration||0);if(!Number.isFinite(start)||!Number.isFinite(end)||end<=start)return;const relativeStart=Math.max(0,start-sourceStart),relativeEnd=Math.max(relativeStart,end-sourceStart),safeDuration=Math.max(.001,duration);if(video.currentTime<relativeStart||video.currentTime>relativeEnd)video.currentTime=relativeStart;const region=$("#editor-trim-region");if(region){region.style.left=`${Math.max(0,relativeStart/safeDuration*100)}%`;region.style.width=`${Math.max(0,(relativeEnd-relativeStart)/safeDuration*100)}%`;}$("#editor-start-handle").value=relativeStart;$("#editor-end-handle").value=relativeEnd;text("#editor-range-label",`${relativeStart.toFixed(2)}s to ${relativeEnd.toFixed(2)}s selected`);text("#editor-trim-duration",`Selected duration: ${(relativeEnd-relativeStart).toFixed(2)} sec`);updateExportSummary();updateCaptionOverlay();}
  function updateEditorRange(field) {
    const clip=state.clips[state.selectedClip];if(!clip)return;
    const sourceStart=Number(clip.start||0),sourceEnd=sourceStart+Number(clip.duration||0),priorStart=Number(clip.editor_trim_start??sourceStart),priorEnd=Number(clip.editor_trim_end??sourceEnd);
    let start=Number($("#editor-start").value),end=Number($("#editor-end").value),clamped=false;
    if(!Number.isFinite(start)||!Number.isFinite(end)){start=priorStart;end=priorEnd;clamped=true;}
    if(field==="start") { const safe=Math.max(sourceStart,Math.min(start,Math.min(sourceEnd-.01,end-.01)));clamped ||= safe!==start;start=safe; }
    else { const safe=Math.min(sourceEnd,Math.max(end,Math.max(sourceStart+.01,start+.01)));clamped ||= safe!==end;end=safe; }
    if(end<=start){start=priorStart;end=priorEnd;clamped=true;}
    clip.editor_trim_start=start;clip.editor_trim_end=end;
    $("#editor-start").value=start;$("#editor-end").value=end;$("#editor-inspector-start").value=start;$("#editor-inspector-end").value=end;
    syncEditorPreview();text("#editor-trim-feedback",clamped?"Invalid boundary adjusted to stay within the clip.":"Trim updated. The original clip remains unchanged.");
  }
  function renderEditorWorkspace() {
    ensureEditorWorkspace(); const clip = state.clips[state.selectedClip];
    if (!clip) { html("#editor-clip-list", ""); $("#editor-clip-empty")?.classList.remove("hidden"); text("#editor-preview-name", "No clip selected"); $("#editor-preview")?.removeAttribute("src"); const exportButton=$("#editor-export-selected");if(exportButton)exportButton.disabled=true;return; }
    $("#editor-clip-empty")?.classList.add("hidden"); text("#editor-clip-count", String(state.clips.length));
    $("#editor-export-selected").disabled=false;
    html("#editor-clip-list", state.clips.map((item,index)=>`<button type="button" class="editor-clip-item${index===state.selectedClip?" active":""}" data-editor-clip="${escape(item.clip_id||item.filename)}" aria-pressed="${index===state.selectedClip}"><span class="editor-clip-thumb">${item.thumbnail_url?`<img src="${escape(item.thumbnail_url)}" alt="" loading="lazy">`:'<span aria-hidden="true">▶</span>'}</span><span class="editor-clip-copy"><strong title="${escape(item.title||item.filename)}">${escape(item.title||item.filename||"Untitled clip")}</strong><small>${Number(item.duration||0).toFixed(1)} sec · ${item.media_url?"Available":"Unavailable"}</small></span></button>`).join(""));
    text("#editor-selected-name", clip.title || clip.filename || "Untitled clip"); text("#editor-preview-name", clip.title || clip.filename || "Untitled clip");
    const project = state.jobs.find((job)=>job.id===state.jobId); text("#editor-time-label", project?.project_display_name || "Selected project");
    const preview=$("#editor-preview"), mediaUrl=clip.display_media_url||clip.media_url;
    if(preview&&mediaUrl&&preview.dataset.mediaUrl!==mediaUrl){preview.dataset.mediaUrl=mediaUrl;preview.src=mediaUrl;preview.load();}
    const start=Number(clip.editor_trim_start??clip.start??0), end=Number(clip.editor_trim_end??(Number(clip.start||0)+Number(clip.duration||0)));
    $("#editor-start").value=start; $("#editor-end").value=end; $("#editor-inspector-start").value=start; $("#editor-inspector-end").value=end;
    $("#editor-start-handle").min=0; $("#editor-start-handle").max=Math.max(.01,end-.01); $("#editor-end-handle").min=Math.min(end,start+.01); $("#editor-end-handle").max=end; $("#editor-start-handle").value=Math.min(start,end-.01); $("#editor-end-handle").value=end;
    $("#editor-playhead").max=Math.max(.01,Number(clip.duration||0)); $("#editor-playhead").value=0;
    text("#editor-original-duration", `Original clip: ${Number(clip.duration||0).toFixed(2)} sec`); text("#editor-trim-duration", `Selected duration: ${Number(clip.duration||0).toFixed(2)} sec`); text("#editor-range-label",`${Number(clip.duration||0).toFixed(2)}s selected`); text("#editor-ruler-end",`${Number(clip.duration||0).toFixed(1)}s`);
    const draft = getCaptionDraft(clip); renderCaptionDraft(clip, draft);
    text("#editor-caption-detail",clip.caption_available?"Automatic transcript captions are available. You may also add manual segments.":"Automatic captions unavailable: no saved transcript is available. Manual captions remain available.");$("#editor-caption-load-transcript").hidden=!clip.caption_available||Boolean(draft.segments.length);
    const mode = clip.editor_layout_mode || clip.layout_mode || project?.source?.layout_mode || "solo_focus";
    const layoutRadio = $(`input[name="editor-layout"][value="${mode}"]`); if (layoutRadio) layoutRadio.checked = true;
    text("#editor-layout-feedback", clip.layout_fallback ? `Previous export used fallback: ${clip.layout_reason || "layout analysis unavailable"}` : "Layout selection is applied on the next export; preview is unchanged.");
    const meta = clip.streams || clip.metadata || {}; text("#editor-audio-status", clip.audio_available === false || clip.has_audio === false || meta.audio === false || meta.has_audio === false ? "No audio stream detected." : "Audio is present or unknown; source audio is preserved during export.");
    state.selectedClipId=clip.clip_id||clip.filename; syncEditorPreview(); setInspectorTab(state.inspectorTab); updateExportSummary(); updateCaptionOverlay();
    try{localStorage.setItem("clipping-studio.editor-selection",JSON.stringify({projectId:state.jobId,clipId:state.selectedClipId}));}catch(_){}
  }

  function selectEditorClip(clipId) { const index=state.clips.findIndex((clip)=>clip.clip_id===clipId||clip.filename===clipId); if(index<0)return; state.selectedClip=index; state.selectedClipId=state.clips[index].clip_id||state.clips[index].filename; renderEditorWorkspace(); }
  function setInspectorTab(name) {
    if (!document.querySelector(`#inspector-panel-${name}`)) return;
    state.inspectorTab=name;
    $$('[data-inspector-tab]').forEach((button)=>{const active=button.dataset.inspectorTab===name;button.classList.toggle("active",active);button.setAttribute("aria-selected",String(active));button.tabIndex=active?0:-1;});
    $$("#editor-inspector-panel [role=tabpanel]").forEach((panel)=>{const active=panel.id===`inspector-panel-${name}`;panel.hidden=!active;panel.classList.toggle("active",active);});
  }
  function captionDraftKey(clip) { return clip.clip_id || clip.filename; }
  function getCaptionDraft(clip) {
    const key=captionDraftKey(clip);
    if(!state.captionDrafts[key]) { const style=clip.caption_style||{},name=typeof style==="string"?style:style.name; state.captionDrafts[key]={segments:(clip.caption_segments||[]).map((item)=>({start:Number(item.start),end:Number(item.end),text:String(item.text||"")})),style:name||"classic",selectedIndex:-1,dirty:false}; }
    return state.captionDrafts[key];
  }
  function renderCaptionDraft(clip,draft) {
    html("#editor-caption-list",draft.segments.map((item,index)=>`<button type="button" class="caption-segment${index===draft.selectedIndex?" selected":""}" data-caption-index="${index}" aria-pressed="${index===draft.selectedIndex}"><span>${formatTime(item.start)} - ${formatTime(item.end)}</span><strong>${escape(item.text||"Untitled caption")}</strong></button>`).join("")||'<p class="inspector-note">No caption segments yet. Add one to create a manual caption.</p>');
    const selected=draft.segments[draft.selectedIndex]; $("#editor-caption-text").value=selected?.text||""; $("#editor-caption-start").value=selected?.start??0; $("#editor-caption-end").value=selected?.end??Math.min(1,Number(clip.duration||1)); $("#editor-caption-style").value=draft.style; $("#editor-caption-remove").disabled=!selected;
    text("#editor-caption-feedback",draft.dirty?"Unsaved caption edits":"Caption edits are saved with the clip metadata."); updateCaptionOverlay();
  }
  async function loadTranscriptCaptions() {
    const clip=state.clips[state.selectedClip];if(!clip)return;const button=$("#editor-caption-load-transcript");button.disabled=true;text("#editor-caption-feedback","Loading timestamped transcript captions...");
    const editorStart=Number($("#editor-start").value),editorEnd=Number($("#editor-end").value),clipOffset=Math.max(0,editorStart-Number(clip.start||0));
    try{const result=await api(`/api/jobs/${encodeURIComponent(state.jobId)}/captions`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({filename:clip.filename,media_url:clip.media_url,format:"both",clip_offset:clipOffset,editor_duration:editorEnd-editorStart,editor_start:editorStart,editor_end:editorEnd})});const draft=getCaptionDraft(clip);draft.segments=(result.captions||[]).map((item)=>({start:Number(item.start),end:Number(item.end),text:String(item.text||"")}));draft.selectedIndex=-1;draft.dirty=false;clip.caption_available=Boolean(result.caption_available);renderCaptionDraft(clip,draft);$("#editor-caption-load-transcript").hidden=true;text("#editor-caption-feedback",result.caption_available?"Transcript captions loaded. Edit segments and save to burn them into a new MP4.":result.caption_status||"No transcript text is available for this clip.");}
    catch(error){text("#editor-caption-feedback",`Transcript captions unavailable: ${error.message}`);}finally{button.disabled=false;}
  }
  function addCaptionDraft() {
    const clip=state.clips[state.selectedClip];if(!clip)return;const draft=getCaptionDraft(clip),duration=Number($("#editor-end").value)-Number($("#editor-start").value),start=Math.min(Math.max(0,Number($("#editor-playhead").value)||0),Math.max(0,duration-.05)),end=Math.min(duration,start+Math.min(1,Math.max(.05,duration-start)));
    if(end<=start)return text("#editor-caption-feedback","The selected trim is too short for a caption segment.");draft.segments.push({start:Number(start.toFixed(2)),end:Number(end.toFixed(2)),text:""});draft.selectedIndex=draft.segments.length-1;draft.dirty=true;renderCaptionDraft(clip,draft);$("#editor-caption-text").focus();
  }
  function stageCaptionDraft() {
    const clip=state.clips[state.selectedClip];if(!clip)return;const draft=getCaptionDraft(clip),selected=draft.segments[draft.selectedIndex];draft.style=$("#editor-caption-style").value;
    if(selected){selected.text=$("#editor-caption-text").value;selected.start=Number($("#editor-caption-start").value);selected.end=Number($("#editor-caption-end").value);draft.dirty=true;}
    text("#editor-caption-feedback",draft.dirty?"Unsaved caption edits · preview updates as you edit":"Add a segment to start editing captions.");updateCaptionOverlay();updateExportSummary();
  }
  function updateCaptionDraft() {
    const clip=state.clips[state.selectedClip];if(!clip)return;const draft=getCaptionDraft(clip),start=Number($("#editor-caption-start").value),end=Number($("#editor-caption-end").value),value=$("#editor-caption-text").value.trim(),duration=Number($("#editor-end").value)-Number($("#editor-start").value);
    if(!value)return text("#editor-caption-feedback","Enter caption text before applying this segment.");if(!Number.isFinite(start)||!Number.isFinite(end)||start<0||end<=start||end>duration+.001)return text("#editor-caption-feedback","Caption times must be inside the selected clip-relative trim range.");
    const item={start:Number(start.toFixed(3)),end:Number(end.toFixed(3)),text:value};if(draft.selectedIndex<0){draft.segments.push(item);draft.selectedIndex=draft.segments.length-1;}else draft.segments[draft.selectedIndex]=item;draft.style=$("#editor-caption-style").value;draft.dirty=true;renderCaptionDraft(clip,draft);text("#editor-caption-feedback","Caption updated in preview. Save & burn to persist and export it.");
  }
  function removeCaptionDraft() { const clip=state.clips[state.selectedClip];if(!clip)return;const draft=getCaptionDraft(clip);if(draft.selectedIndex<0)return;draft.segments.splice(draft.selectedIndex,1);draft.selectedIndex=-1;draft.dirty=true;renderCaptionDraft(clip,draft);text("#editor-caption-feedback","Segment removed from the draft. Save & burn to persist the change."); }
  function updateCaptionOverlay() {
    const clip=state.clips[state.selectedClip],video=$("#editor-preview");if(!clip||!video)return;const draft=getCaptionDraft(clip),duration=Number($("#editor-end").value)-Number($("#editor-start").value),time=video.currentTime-Math.max(0,Number($("#editor-start").value)-Number(clip.start||0));let current=draft.segments.find((item)=>time>=Number(item.start)&&time<=Number(item.end));
    if(draft.selectedIndex>=0){const selected=draft.segments[draft.selectedIndex],start=Number($("#editor-caption-start").value),end=Number($("#editor-caption-end").value),captionText=$("#editor-caption-text").value.trim();if(selected&&captionText&&Number.isFinite(start)&&Number.isFinite(end)&&end>start&&end<=duration+.001&&time>=start&&time<=end)current={...selected,start,end,text:captionText};}
    text("#editor-caption-overlay",current?.text||"");const overlay=$("#editor-caption-overlay");overlay?.classList.toggle("caption-bold",draft.style==="bold");overlay?.classList.toggle("caption-minimal",draft.style==="minimal");
  }
  function updateExportSummary() {
    const clip=state.clips[state.selectedClip];if(!clip)return;const start=Number($("#editor-start").value),end=Number($("#editor-end").value),draft=getCaptionDraft(clip),project=state.jobs.find((job)=>job.id===state.jobId),layout=clip.editor_layout_mode||clip.layout_mode||project?.source?.layout_mode||"solo_focus";
    text("#editor-export-project",project?.project_display_name||"Selected project");text("#editor-export-clip",clip.title||clip.filename||"Selected clip");text("#editor-export-duration",Number.isFinite(end-start)?`${Math.max(0,end-start).toFixed(2)} sec`:"N/A");text("#editor-export-layout",layout.replaceAll("_"," "));text("#editor-export-captions",draft.segments.length?`${draft.segments.length} segment(s) - ${draft.style}`:"Off");
  }
  async function applyCaptionEdit() {
    const clip=state.clips[state.selectedClip];if(!clip)return;const draft=getCaptionDraft(clip),button=$("#editor-caption-apply"),duration=Number($("#editor-end").value)-Number($("#editor-start").value);
    if(draft.selectedIndex>=0)updateCaptionDraft();
    if(draft.segments.some((item)=>!String(item.text||"").trim()||!Number.isFinite(Number(item.start))||!Number.isFinite(Number(item.end))||Number(item.start)<0||Number(item.end)<=Number(item.start)||Number(item.end)>duration+.001))return text("#editor-caption-feedback","Every caption must have text and valid times inside the selected trim range.");
    button.disabled=true;text("#editor-caption-feedback","Saving captions and rendering a captioned MP4...");
    try{const styleName=draft.style,style={font_size:styleName==="bold"?48:42,bold:styleName!=="minimal",name:styleName,alignment:2,margin_v:70},editorStart=Number($("#editor-start").value),editorEnd=Number($("#editor-end").value),clipOffset=Math.max(0,editorStart-Number(clip.start||0));const result=await api(`/api/jobs/${encodeURIComponent(state.jobId)}/captions`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({filename:clip.filename,media_url:clip.media_url,format:"both",burn:true,captions:draft.segments,style,clip_offset:clipOffset,editor_duration:editorEnd-editorStart,editor_start:editorStart,editor_end:editorEnd})});clip.caption_segments=result.captions||draft.segments;clip.caption_available=Boolean(result.caption_available);clip.caption_style=result.style||style;clip.captioned_media_url=result.burned_url;clip.display_media_url=result.display_media_url;draft.dirty=false;renderEditorWorkspace();text("#editor-caption-feedback",result.burned_url?"Captions saved and captioned MP4 rendered.":"Caption files saved; no burned video URL was returned.");text("#editor-export-status",result.burned_url?"Captioned rendition is ready.":"Caption sidecars are ready.");}
    catch(error){text("#editor-caption-feedback",`Could not save captions: ${error.message}`);}finally{button.disabled=false;}
  }

  function ensureTrashView() {
    if ($("#view-trash")) return;
    const nav = $(".nav"); const button = document.createElement("button"); button.className = "nav-item"; button.dataset.section = "trash"; button.textContent = "Trash"; nav.append(button);
    const view = document.createElement("section"); view.className = "view"; view.id = "view-trash"; view.innerHTML = '<div class="section-heading"><div><span class="eyebrow">RECOVERABLE STORAGE</span><h2>Trash</h2><p>Generated reels can be restored. Original source videos are protected.</p></div><button class="text-button" id="empty-trash-button">Empty Trash</button></div><div class="surface-panel"><p id="trash-summary">Checking storage…</p><div id="trash-projects" class="library-grid"></div><div id="trash-items" class="library-grid"></div></div>';
    $(".main-content").insertBefore(view, $(".diagnostic-panel")); button.addEventListener("click", () => showView("trash")); $("#empty-trash-button").addEventListener("click", () => confirmAction("Empty Trash? This permanently deletes all trashed generated reels.", () => api("/api/trash/empty", { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({confirmed:true}) }).then(loadTrash)));
  }

  async function loadTrash() { try { const [trash, summary] = await Promise.all([api("/api/trash"), api("/api/storage/summary")]); text("#trash-summary", `Trash: ${trash.items.length} item(s) · ${Math.round((summary.trash_storage || 0) / 1024)} KB`); html("#trash-items", trash.items.map(item => `<article class="library-card"><span class="eyebrow">TRASHED REEL</span><h3>${escape(item.filename)}</h3><p>${Math.round(item.size / 1024)} KB · ${escape(item.deleted_at || "")}</p><button class="text-button" data-restore-trash="${item.trash_id}">Restore</button><button class="text-button" data-delete-trash="${item.trash_id}">Permanent Delete</button></article>`).join("") || '<div class="activity-empty">Trash is empty.</div>'); $$("[data-restore-trash]").forEach(b => b.addEventListener("click", () => api("/api/trash/restore", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({trash_id:b.dataset.restoreTrash})}).then(loadTrash).catch(e=>showError(e.message)))); $$("[data-delete-trash]").forEach(b => b.addEventListener("click", () => confirmAction("Permanently delete this generated reel?", () => api("/api/trash/permanent-delete", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({trash_id:b.dataset.deleteTrash,confirmed:true})}).then(loadTrash)))); } catch (error) { showError(error.message); } }
  function confirmAction(message, action) { const dialog = document.createElement("dialog"); dialog.innerHTML = `<form method="dialog"><p>${escape(message)}</p><button value="cancel">Cancel</button><button value="confirm">Confirm</button></form>`; document.body.append(dialog); dialog.addEventListener("close", () => { const confirmed = dialog.returnValue === "confirm"; dialog.remove(); if (confirmed) action().catch(error => showError(error.message)); }); dialog.showModal(); }
  function moveToTrash(itemId) { confirmAction(`Move ${itemId.slice(0, 8)}… to Trash?`, () => api("/api/trash/move", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({item_id:itemId})}).then((result) => { const failed = (result.results || []).filter((entry) => !entry.ok); if (failed.length) throw new Error(failed.map((entry) => entry.error || "Move failed").join("; ")); diag("error", "Clip moved to Trash"); return loadWorkspace(); }).then(() => state.jobId ? openJob(state.jobId, false) : null).then(loadTrash)); }
  function deleteProject(job) { confirmAction(`Move project ${job.source?.filename || job.id.slice(0, 8)} and ${job.clips?.length || 0} generated clip(s) to Trash?`, () => api("/api/trash/projects/move", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({project_id:job.project_id})}).then(loadWorkspace).then(loadTrash)); }
  function renameProject(job) { const name = window.prompt("Project name", job.project_display_name || job.source?.filename || ""); if (name === null) return; api(`/api/projects/${job.project_id}/rename`, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({name})}).then(loadWorkspace).catch(e => showError(e.message)); }
  function renameClip(clip) { const name = window.prompt("Clip name", clip.title || clip.filename || ""); if (name === null || !state.jobId) return; api(`/api/projects/${state.jobs.find((job) => job.id === state.jobId)?.project_id}/clips/${clip.clip_id}/rename`, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({name})}).then(() => openJob(state.jobId, false)).catch(e => showError(e.message)); }
  function openOutputFolder(job) { api(`/api/projects/${job.project_id}/open-folder`, {method:"POST"}).catch(e => showError(e.message)); }

  async function loadTrashProjects() { try { const data = await api("/api/trash/projects"); html("#trash-projects", data.items.map(item => `<article class="library-card"><span class="eyebrow">TRASHED PROJECT</span><h3>${escape(item.name)}</h3><p>${item.clip_count} generated clip(s) · ${escape(item.deleted_at || "")}</p><button class="text-button" data-restore-project="${item.trash_id}">Restore Project</button><button class="text-button danger-button" data-delete-project="${item.trash_id}">Permanently Delete Project</button></article>`).join("")); $$('[data-restore-project]').forEach(b => b.addEventListener("click", () => api("/api/trash/projects/restore", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({trash_id:b.dataset.restoreProject})}).then(loadWorkspace).then(loadTrashProjects).catch(e => showError(e.message)))); $$('[data-delete-project]').forEach(b => b.addEventListener("click", () => confirmAction("Permanently delete this project and its generated assets? This is irreversible.", () => api("/api/trash/projects/permanent-delete", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({trash_id:b.dataset.deleteProject,confirmed:true})}).then(loadTrashProjects).catch(e => showError(e.message))))); } catch (error) { showError(error.message); } }
  function ensureTrashView() {
    if ($("#view-trash")) return;
    const nav = $(".nav"); const button = document.createElement("button"); button.className = "nav-item"; button.dataset.section = "trash"; button.textContent = "Trash"; nav.append(button);
    const view = document.createElement("section"); view.className = "view"; view.id = "view-trash"; view.innerHTML = '<div class="section-heading"><div><span class="eyebrow">RECOVERABLE STORAGE</span><h2>Trash</h2><p>Generated assets can be restored or permanently removed. Original sources stay protected.</p></div><div class="trash-heading-actions"><button class="text-button" id="clear-trash-selection" type="button">Clear selection</button><button class="danger-button" id="bulk-delete-trash" type="button" disabled>Delete selected</button><button class="text-button" id="empty-trash-button" type="button">Empty Trash</button></div></div><div class="trash-toolbar"><label><input type="checkbox" id="select-all-trash"> Select all visible items</label><span id="trash-selection-count">0 selected</span></div><div class="surface-panel"><p id="trash-summary">Checking storage…</p><div id="trash-projects" class="library-grid"></div><div id="trash-items" class="library-grid"></div><div id="trash-empty" class="activity-empty hidden">Trash is empty.</div></div>';
    $(".main-content").insertBefore(view, $(".diagnostic-panel")); button.addEventListener("click", () => showView("trash"));
    $("#clear-trash-selection").addEventListener("click", () => { state.trashSelection.clear(); loadTrash(); });
    $("#select-all-trash").addEventListener("change", (event) => { $$("[data-trash-select]").forEach((box) => { box.checked = event.target.checked; if (box.checked) state.trashSelection.add(box.value); else state.trashSelection.delete(box.value); }); updateTrashSelection(); });
    $("#bulk-delete-trash").addEventListener("click", () => bulkDeleteTrash());
    $("#empty-trash-button").addEventListener("click", () => confirmAction("Permanently delete every item currently in Trash?", () => api("/api/trash/empty", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({confirmed:true})}).then(() => { state.trashSelection.clear(); loadWorkspace(); } ), {title:"Empty Trash", details:"This permanently deletes every trashed generated asset and cannot be undone.", tone:"danger"}));
  }

  function updateTrashSelection() {
    const count = state.trashSelection.size; text("#trash-selection-count", `${count} selected`); const button = $("#bulk-delete-trash"); if (button) button.disabled = !count || state.trashBusy; const all = $$("[data-trash-select]"); const selected = all.filter((box) => box.checked).length; if ($("#select-all-trash")) { $("#select-all-trash").checked = Boolean(all.length && selected === all.length); $("#select-all-trash").indeterminate = Boolean(selected && selected < all.length); }
  }

  function trashCard(item, type) {
    const label = type === "project" ? "TRASHED PROJECT" : "TRASHED CLIP"; const detail = type === "project" ? `${item.clip_count || 0} generated clip(s)` : `${Math.round((item.size || 0) / 1024)} KB`;
    return `<article class="library-card trash-card"><label class="trash-select"><input type="checkbox" data-trash-select value="${escape(item.trash_id)}" ${state.trashSelection.has(item.trash_id) ? "checked" : ""}><span>${label}</span></label><h3>${escape(item.name || item.filename)}</h3><p>${detail} · ${escape(item.deleted_at || "")}</p><div class="trash-card-actions"><button class="text-button" data-restore-trash="${escape(item.trash_id)}" type="button">Restore</button><button class="text-button danger-button" data-delete-trash="${escape(item.trash_id)}" type="button">Permanent Delete</button></div></article>`;
  }

  async function loadTrash() {
    try {
      const [clips, projects, summary] = await Promise.all([api("/api/trash"), api("/api/trash/projects"), api("/api/storage/summary")]);
      const items = [...(projects.items || []).map((item) => ({...item, _type:"project"})), ...(clips.items || []).map((item) => ({...item, _type:"clip"}))];
      const visible = new Set(items.map((item) => item.trash_id)); state.trashSelection = new Set([...state.trashSelection].filter((id) => visible.has(id)));
      html("#trash-projects", items.filter((item) => item._type === "project").map((item) => trashCard(item, "project")).join("")); html("#trash-items", items.filter((item) => item._type === "clip").map((item) => trashCard(item, "clip")).join("")); $("#trash-empty")?.classList.toggle("hidden", items.length !== 0); text("#trash-summary", `${items.length} item(s) · ${Math.round((summary.trash_storage || 0) / 1024)} KB`);
      $$('[data-trash-select]').forEach((box) => box.addEventListener("change", () => { if (box.checked) state.trashSelection.add(box.value); else state.trashSelection.delete(box.value); updateTrashSelection(); }));
      $$('[data-restore-trash]').forEach((b) => b.addEventListener("click", () => { b.disabled = true; const endpoint = b.closest(".trash-card")?.querySelector(".trash-select span")?.textContent === "TRASHED PROJECT" ? "/api/trash/projects/restore" : "/api/trash/restore"; api(endpoint, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({trash_id:b.dataset.restoreTrash})}).then(() => { state.trashSelection.delete(b.dataset.restoreTrash); loadWorkspace(); }).catch((e) => { b.disabled = false; showError(e.message); }); }));
      $$('[data-delete-trash]').forEach((b) => b.addEventListener("click", () => confirmAction("Permanently delete this Trash item?", () => permanentDeleteOne(b), {title:"Permanent Delete", details:"This generated asset cannot be restored.", tone:"danger"})));
      updateTrashSelection();
    } catch (error) { showError(error.message); }
  }

  function permanentDeleteOne(button) { const card = button.closest(".trash-card"); const isProject = card?.querySelector(".trash-select span")?.textContent === "TRASHED PROJECT"; button.disabled = true; const endpoint = isProject ? "/api/trash/projects/permanent-delete" : "/api/trash/permanent-delete"; return api(endpoint, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({trash_id:button.dataset.deleteTrash, confirmed:true})}).then(() => { state.trashSelection.delete(button.dataset.deleteTrash); return loadWorkspace(); }).catch((error) => { button.disabled = false; showError(error.message); throw error; }); }
  function bulkDeleteTrash() { const ids = [...state.trashSelection]; if (!ids.length || state.trashBusy) return; confirmAction(`Permanently delete ${ids.length} selected Trash item${ids.length === 1 ? "" : "s"}?`, () => { state.trashBusy = true; updateTrashSelection(); return api("/api/trash/bulk-permanent-delete", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({trash_ids:ids, confirmed:true})}).then((result) => { if (!result.ok) throw new Error((result.results || []).filter((item) => !item.ok).map((item) => item.error).join("; ") || "Some items could not be deleted"); state.trashSelection.clear(); return loadWorkspace(); }).catch((error) => { showError(error.message); throw error; }).finally(() => { state.trashBusy = false; updateTrashSelection(); }); }, {title:"Delete selected", details:"Permanent deletion cannot be undone. Projects and their generated assets are validated together.", tone:"danger"}); }

  function confirmAction(message, action, options = {}) {
    const dialog = document.createElement("dialog"); dialog.className = "confirm-modal"; dialog.setAttribute("aria-labelledby", "confirm-modal-title"); dialog.innerHTML = `<div class="confirm-modal-card"><span class="eyebrow">${escape(options.tone === "danger" ? "DESTRUCTIVE ACTION" : "CONFIRM ACTION")}</span><h2 id="confirm-modal-title">${escape(options.title || "Confirm action")}</h2><p>${escape(options.details || message)}</p><div class="confirm-modal-actions"><button type="button" data-modal-cancel>Cancel</button><button type="button" class="danger-button" data-modal-confirm>Confirm</button></div></div>`; document.body.append(dialog); const cancel = dialog.querySelector("[data-modal-cancel]"); const confirm = dialog.querySelector("[data-modal-confirm]"); const previous = document.activeElement; let closed = false; const close = () => { if (closed) return; closed = true; dialog.close(); dialog.remove(); previous?.focus?.(); }; dialog.addEventListener("cancel", (event) => { event.preventDefault(); close(); }); cancel.addEventListener("click", close); confirm.addEventListener("click", async () => { confirm.disabled = true; cancel.disabled = true; confirm.textContent = "Working…"; try { await action(); close(); } catch (_) { confirm.disabled = false; cancel.disabled = false; confirm.textContent = "Confirm"; } }); dialog.addEventListener("keydown", (event) => { if (event.key !== "Tab") return; const focusables = [cancel, confirm].filter((item) => !item.disabled); if (focusables.length && (event.target === focusables[focusables.length - 1] && !event.shiftKey || event.target === focusables[0] && event.shiftKey)) { event.preventDefault(); focusables[event.shiftKey ? focusables.length - 1 : 0].focus(); } }); dialog.showModal(); confirm.focus();
  }

  function loadTrashProjects() { return loadTrash(); }

  function toggleCaptions(button) {
    const video = $$(".clip-card video")[Number(button.dataset.index)];
    if (!video) return;
    const on = button.textContent === "On";
    const time = video.currentTime;
    if (video.dataset.captioned) { video.src = on ? video.dataset.clean : video.dataset.captioned; video.load(); video.currentTime = time; }
    else if (video.textTracks[0]) video.textTracks[0].mode = on ? "disabled" : "showing";
    button.textContent = on ? "Off" : "On";
  }

  async function exportCaptions(filename, button) {
    button.disabled = true;
    try {
      const result = await api(`/api/jobs/${state.jobId}/captions`, { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({ filename, format:"both", burn:true }) });
      const clip = state.clips.find((item) => item.filename === filename); if (clip) { clip.caption_segments = result.captions || []; clip.caption_available = Boolean(result.caption_available); clip.captioned_media_url = result.burned_url; clip.display_media_url = result.display_media_url; }
      button.insertAdjacentHTML("afterend", ` <a class="download-link" href="${result.burned_url}" download>Captioned MP4</a>`);
    } catch (error) { showError(error.message); }
    finally { button.disabled = false; }
  }

  function completeJob(job, navigate = true) {
    stopPolling(); rememberJob(job.id);
    if (job.status === "complete") { state.jobId=job.id;state.selectedProjectId=job.id;renderEditor(job.edited_clips?.length ? job.edited_clips : job.clips); const selector = $("#editor-project-select"); if (selector) selector.value = job.id; text("#job-status", "Completed"); diag("submit", "complete"); if (navigate) showView("editor"); }
    else { text("#job-status", statusLabel(job)); diag("submit", job.status); diag("error", job.error || job.stage); }
    $("#generate-button").disabled = false;
    $("#processing-bar")?.classList.add("hidden");
  }

  function pollJob(id) {
    stopPolling(); rememberJob(id); showView("generator"); diag("submit", "tracking"); $("#processing-bar")?.classList.remove("hidden");
    const poll = async () => {
      try {
        const result = await api(`/api/jobs/${id}`); const job = result.job;
        if (terminal.has(job.status)) return completeJob(job);
        text("#job-status", `${job.stage} · ${job.progress}%`); text("#job-progress", `${job.progress}%`);
      } catch (error) { stopPolling(); showError(error.message); }
    };
    poll(); state.polling = setInterval(poll, 800);
  }

  async function openJob(id, navigate = true) { try { const { job } = await api(`/api/jobs/${id}`); terminal.has(job.status) ? completeJob(job, navigate) : pollJob(id); } catch (error) { showError(error.message); } }
  async function retryJob(id) { try { const { job } = await api(`/api/jobs/${id}/retry`, { method:"POST" }); pollJob(job.id); } catch (error) { showError(error.message); } }

  async function submitJob(event) {
    event.preventDefault(); clearError(); const body = new FormData();
    if (state.mode === "file") { const file = $("#file-input").files[0]; if (!file) return showError("Choose a video file first."); body.append("file", file); }
    else if (state.mode === "existing") { if (!$("#existing-input").value) return showError("Choose an existing video."); body.append("existing_id", $("#existing-input").value); }
    else { const url = $("#url-input").value.trim(); if (!url) return showError("Enter an authorized URL."); body.append("url", url); }
    ["max-clips", "min-duration", "max-duration"].forEach((id) => body.append(id.replace(/-/g, "_"), $("#" + id).value));
    body.append("mode", $("#detection-mode").value); body.append("framing_mode", $("#framing-mode")?.value || "center"); body.append("layout_mode", $("#layout-mode")?.value || "solo_focus"); body.append("captions_enabled", $("#captions-enabled").checked ? "1" : "0"); body.append("project_name", $("#project-name")?.value.trim() || "");
    $("#generate-button").disabled = true; $("#processing-bar")?.classList.remove("hidden"); diag("submit", "sending");
    try { const { job } = await api("/api/jobs", { method:"POST", body }); pollJob(job.id); }
    catch (error) { $("#generate-button").disabled = false; $("#processing-bar")?.classList.add("hidden"); showError(error.message); }
  }

  function switchSourceMode() { ["file","existing","url"].forEach((mode) => $("#" + mode + "-mode")?.classList.toggle("hidden", state.mode !== mode)); $$(".tab").forEach((tab) => tab.classList.toggle("active", tab.dataset.mode === state.mode)); }
  function ensureProjectNameControl() { if ($("#project-name")) return; const anchor = $("#max-clips")?.closest(".form-grid"); if (!anchor) return; const label = document.createElement("label"); label.innerHTML = '<span class="field-label">PROJECT NAME</span><input class="text-input" id="project-name" maxlength="120" placeholder="Suggested from the source title">'; anchor.parentNode.insertBefore(label, anchor); }

  async function exportEdits() {
    if (!state.jobId || !state.clips[state.selectedClip]) return;
    const clip = state.clips[state.selectedClip], button=$("#editor-export-selected");
    const start = Number($("#editor-start").value), end = Number($("#editor-end").value);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return text("#editor-export-status","End time must be later than Start.");
    const layout_mode=clip.editor_layout_mode||clip.layout_mode||"solo_focus", clips = [{ filename:clip.source_filename || clip.filename, start, end, layout_mode }];
    button.disabled=true;button.setAttribute("aria-busy","true");text("#editor-export-status",`Exporting ${clip.title||clip.filename} · ${ (end-start).toFixed(2)} sec…`);text("#editor-save-status","Exporting");
    try { const result = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/export`, { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({ clips }) }); const exported=result.clips?.[0];if(!exported?.media_url)throw new Error("Export returned no playable media URL.");state.clips=[...state.clips,...result.clips];state.selectedClipId=exported.clip_id||exported.filename;state.selectedClip=state.clips.length-1;renderEditor(state.clips);selectEditorClip(state.selectedClipId);text("#editor-export-status",`Export ready: ${exported.filename} · ${Number(exported.duration||0).toFixed(2)} sec`);text("#editor-save-status","Export complete"); }
    catch (error) { text("#editor-export-status",`Export failed: ${error.message}`);text("#editor-save-status","Export failed"); }
    finally { button.disabled=false;button.removeAttribute("aria-busy"); }
  }

  async function loadWorkspace() {
    try {
      const [health, jobsData, videosData, settings] = await Promise.all([api("/api/health"), api("/api/jobs"), api("/api/videos"), api("/api/settings")]);
      state.jobs = jobsData.jobs || [];
      const projectSelect=$("#editor-project-select"); if(projectSelect){const projects=state.jobs.filter((job)=>job.status==="complete"&&(job.clips||[]).some((clip)=>!clip.trashed&&clip.media_url));const selected=projects.find((job)=>job.id===state.jobId)||projects.find((job)=>job.id===localStorage.getItem("clipping-studio.latest-job"))||projects[0];projectSelect.innerHTML=projects.map((job)=>`<option value="${escape(job.id)}">${escape(job.project_display_name||job.source?.filename||job.id.slice(0,8))}</option>`).join("");projectSelect.value=selected?.id||"";$("#editor-project-select-wrap").classList.toggle("hidden",projects.length<2);const card=$("#editor-project-card");card.classList.toggle("hidden",projects.length!==1);card.innerHTML=projects.length===1?`<strong>${escape(projects[0].project_display_name||projects[0].source?.filename||"Project")}</strong><small>1 project available</small>`:projects.length===0?'<span>No completed project with available clips.</span>':"";if(selected){state.jobs=jobsData.jobs||[];}}
      text("#sidebar-version", health.version); text("#stat-projects", state.jobs.length); text("#stat-videos", videosData.videos.length); text("#stat-clips", state.jobs.reduce((sum, job) => sum + (job.clips?.length || 0), 0)); text("#stat-health", "Online"); text("#stat-engine", `${health.version} · local`); text("#disk-status", `${Math.round(health.free_bytes / 1073741824)} GB free`);
      text("#setting-version", health.version); text("#setting-server", `127.0.0.1:${settings.port}`); text("#setting-storage", `${state.jobs.length} projects`); text("#setting-ffmpeg", settings.ffmpeg ? "Available" : "Unavailable"); text("#setting-ffprobe", settings.ffprobe ? "Available" : "Unavailable"); text("#setting-whisper", settings.whisper_cpp ? "Available" : "Not configured");
      diag("health", `ok ${health.version}`); renderProjects(); renderVideos(videosData.videos); loadStudioInventory(); loadTrash(); loadTrashProjects();
      const remembered = localStorage.getItem("clipping-studio.latest-job"); const preferred = state.jobs.find((job) => job.id === remembered && job.status === "complete") || state.jobs.find((job) => job.status === "complete");
      if (preferred) await openJob(preferred.id, false);
    } catch (error) { diag("health", "unavailable"); showError(error.message); }
  }

  function ensureFramingControl() {
    if ($("#framing-mode")) return;
    const template = $("#framing-control-template");
    const grid = $(".form-grid");
    if (!template || !grid) return;
    const content = template.content.cloneNode(true);
    const label = content.querySelector("label");
    const note = content.querySelector(".framing-help");
    if (label) grid.append(label);
    if (note) grid.after(note);
  }

  function ensureLayoutControl() {
    if ($("#layout-mode")) return;
    const template = $("#layout-control-template");
    const grid = $(".form-grid");
    if (!template || !grid) return;
    const content = template.content.cloneNode(true);
    const label = content.querySelector("label");
    const note = content.querySelector(".layout-help");
    if (label) grid.append(label);
    if (note) grid.after(note);
  }

  async function saveSubtitleState(){if(!state.subtitle||!state.subtitle.dirty)return;const button=$("#subtitle-save");button.disabled=true;text("#subtitle-save-status","Saving...");try{const url="/api/studios/projects/"+encodeURIComponent(state.selectedProjectId)+"/assets/"+encodeURIComponent(state.selectedAssetId)+"/subtitles";const data=await api(url,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision:state.subtitle.revision,segments:state.subtitle.captions.segments,style:state.subtitle.captions.style||{},coordinate_space:"asset-relative"})});state.subtitle.revision=data.revision;state.subtitle.captions=data.captions;state.subtitle.dirty=false;text("#subtitle-save-status","Saved");renderSubtitleSegments();}catch(error){text("#subtitle-save-status","Save failed: "+error.message);}finally{button.disabled=false;}}
  // The legacy declarations above are retained for compatibility with older markup. These
  // idempotent implementations are installed once during startup so current studio markup
  // uses the repaired lifecycle without rebuilding focused controls on every keystroke.
  function repairedTimelineTime(event) {
    const scroll = $(".subtitle-timeline-scroll");
    const canvas = $(".subtitle-timeline-canvas");
    const video = $("#subtitle-preview");
    const duration = Number(video?.duration || state.subtitle?.asset?.duration || 0);
    if (!scroll || !canvas || !Number.isFinite(duration) || duration <= 0) return 0;
    const rect = canvas.getBoundingClientRect();
    const x = Math.max(0, Math.min(canvas.scrollWidth, event.clientX - rect.left + scroll.scrollLeft));
    return Math.max(0, Math.min(duration, x / Math.max(1, canvas.scrollWidth) * duration));
  }

  function repairedRenderSegments() {
    const node = $("#subtitle-segments");
    const segments = state.subtitle?.captions?.segments || [];
    if (!node) return;
    const active = document.activeElement;
    const activeId = active?.closest?.("[data-segment-id]")?.dataset.segmentId;
    const cursor = active?.selectionStart;
    node.querySelectorAll("[data-segment-id]").forEach((card) => {
      const segment = segments.find((item) => item.id === card.dataset.segmentId);
      if (!segment) card.remove();
    });
    if (!segments.length) {
      node.textContent = "No subtitle segments yet. Add one manually or generate automatic subtitles.";
      renderSubtitleTimeline();
      return;
    }
    segments.forEach((segment) => {
      let card = node.querySelector(`[data-segment-id="${CSS.escape(segment.id)}"]`);
      if (!card) {
        card = document.createElement("article");
        card.className = "subtitle-segment-card";
        card.dataset.segmentId = segment.id;
        card.innerHTML = '<div class="subtitle-segment-times"><input class="text-input segment-start" type="number" min="0" step=".01" aria-label="Start time"><input class="text-input segment-end" type="number" min="0" step=".01" aria-label="End time"><button class="text-button segment-seek" type="button">Seek</button><button class="text-button danger segment-delete" type="button">Delete</button></div><textarea class="text-input segment-text" rows="2" aria-label="Subtitle text"></textarea>';
        card.addEventListener("click", () => { state.subtitle.selectedId = segment.id; repairedRenderSegments(); });
        card.querySelector(".segment-seek").addEventListener("click", (event) => { event.stopPropagation(); $("#subtitle-preview").currentTime = segment.start; });
        card.querySelector(".segment-delete").addEventListener("click", (event) => { event.stopPropagation(); state.subtitle.captions.segments = state.subtitle.captions.segments.filter((item) => item.id !== segment.id); subtitleMarkDirty("Unsaved changes"); });
        card.querySelector(".segment-text").addEventListener("input", (event) => { segment.text = event.target.value; subtitleMarkDirty("Unsaved changes"); });
        card.querySelector(".segment-start").addEventListener("change", (event) => { segment.start = Number(event.target.value); subtitleMarkDirty("Unsaved timing changes"); });
        card.querySelector(".segment-end").addEventListener("change", (event) => { segment.end = Number(event.target.value); subtitleMarkDirty("Unsaved timing changes"); });
        node.append(card);
      }
      card.classList.toggle("selected", state.subtitle.selectedId === segment.id);
      const start = card.querySelector(".segment-start");
      const end = card.querySelector(".segment-end");
      const textArea = card.querySelector(".segment-text");
      if (document.activeElement !== start) start.value = segment.start;
      if (document.activeElement !== end) end.value = segment.end;
      if (document.activeElement !== textArea) textArea.value = segment.text || "";
    });
    if (activeId && node.querySelector(`[data-segment-id="${CSS.escape(activeId)}"]`)?.contains(active) && cursor != null) active.setSelectionRange(cursor, cursor);
    renderSubtitleTimeline();
  }

  function repairedSaveSubtitleState() {
    if (!state.subtitle?.dirty) return;
    const identity = { project: state.selectedProjectId, asset: state.selectedAssetId, revision: state.subtitle.revision, request: `${Date.now()}-${Math.random()}` };
    const button = $("#subtitle-save");
    if (button) button.disabled = true;
    text("#subtitle-save-status", "Saving…");
    const payload = JSON.parse(JSON.stringify({ revision: identity.revision, segments: state.subtitle.captions.segments, style: state.subtitle.captions.style || {}, coordinate_space: "asset-relative" }));
    api(`/api/studios/projects/${encodeURIComponent(identity.project)}/assets/${encodeURIComponent(identity.asset)}/subtitles`, { method:"PATCH", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload) })
      .then((data) => {
        if (state.selectedProjectId !== identity.project || state.selectedAssetId !== identity.asset || state.subtitle?.revision !== identity.revision) return;
        state.subtitle.revision = data.revision;
        state.subtitle.captions = data.captions;
        state.subtitle.dirty = false;
        text("#subtitle-save-status", "Saved");
        repairedRenderSegments();
      })
      .catch((error) => text("#subtitle-save-status", `Save failed: ${error.message}`))
      .finally(() => { if (button) button.disabled = false; });
  }

  function timelineSegments() { return state.subtitle?.captions?.segments || []; }
  function cloneSegments() { return JSON.parse(JSON.stringify(timelineSegments())); }
  function ensureHistory() { if (!state.subtitle) return; state.subtitle.history ||= {undo:[],redo:[]}; }
  function rememberTimelineEdit(before, after) { ensureHistory(); if (JSON.stringify(before) === JSON.stringify(after)) return; state.subtitle.history.undo.push(before); state.subtitle.history.undo=state.subtitle.history.undo.slice(-80); state.subtitle.history.redo=[]; state.subtitle.dirty=true; }
  function restoreTimelineSnapshot(snapshot) { if (!state.subtitle) return; state.subtitle.captions.segments=JSON.parse(JSON.stringify(snapshot)); state.subtitle.selectedId=state.subtitle.captions.segments.find(item=>item.id===state.subtitle.selectedId)?.id || null; renderSubtitleSegments(); repairedRenderTimeline(); repairedUpdateOverlay(); text("#subtitle-save-status","Unsaved changes"); }
  function undoTimeline() { ensureHistory(); const item=state.subtitle.history.undo.pop(); if (!item) return; state.subtitle.history.redo.push(cloneSegments()); restoreTimelineSnapshot(item); }
  function redoTimeline() { ensureHistory(); const item=state.subtitle.history.redo.pop(); if (!item) return; state.subtitle.history.undo.push(cloneSegments()); restoreTimelineSnapshot(item); }
  function segmentBounds(segment, before, after, duration) {
    const min=.05, previous=before.filter(item=>item.id!==segment.id).filter(item=>item.end<=segment.start).sort((a,b)=>b.end-a.end)[0], next=after.filter(item=>item.id!==segment.id).filter(item=>item.start>=segment.end).sort((a,b)=>a.start-b.start)[0];
    return {start:Math.max(previous?.end||0, Math.min(segment.start, segment.end-min)), end:Math.min(next?.start||duration, Math.max(segment.end, segment.start+min))};
  }
  function snapTime(value, duration, enabled, neighbors) { if (!enabled) return value; const tolerance=Math.max(.04, duration/1000); const target=neighbors.find(item=>Math.abs(item-value)<=tolerance); return target===undefined ? value : target; }
  function addSubtitleAtPlayhead() { if (!state.subtitle) return; const video=$("#subtitle-preview"), duration=Number(video.duration||state.subtitle.asset.duration||0), start=Math.max(0,Number(video.currentTime)||0), segments=timelineSegments(); const next=segments.find(item=>item.start>=start), end=Math.min(duration,next?.start||duration,start+2); if (end-start<.05) return text("#subtitle-save-status","No available subtitle interval at the playhead"); const before=cloneSegments(), item={id:crypto.randomUUID?crypto.randomUUID():`manual-${Date.now()}`,start,end,text:"",origin:"manual",coordinate_space:"asset-relative"}; segments.push(item); segments.sort((a,b)=>a.start-b.start); state.subtitle.selectedId=item.id; rememberTimelineEdit(before,cloneSegments()); renderSubtitleSegments(); repairedRenderTimeline(); setTimeout(()=>document.querySelector(`[data-segment-id="${item.id}"] .segment-text`)?.focus(),0); }
  function deleteSelectedSubtitle() { const selected=state.subtitle?.selectedId; if (!selected) return; const before=cloneSegments(); state.subtitle.captions.segments=timelineSegments().filter(item=>item.id!==selected); state.subtitle.selectedId=null; rememberTimelineEdit(before,cloneSegments()); renderSubtitleSegments(); }
  function splitSelectedSubtitle() { const selected=timelineSegments().find(item=>item.id===state.subtitle?.selectedId), video=$("#subtitle-preview"), at=Number(video?.currentTime); if (!selected || !(at>selected.start+.05 && at<selected.end-.05)) return; const before=cloneSegments(), words=String(selected.text||"").trim().split(/\s+/), cut=Math.ceil(words.length/2); selected.end=at; const second={...selected,id:crypto.randomUUID?crypto.randomUUID():`split-${Date.now()}`,start:at,end:before.find(item=>item.id===selected.id)?.end||at+.05,text:words.slice(cut).join(" ")}; selected.text=words.slice(0,cut).join(" "); state.subtitle.captions.segments.push(second); state.subtitle.captions.segments.sort((a,b)=>a.start-b.start); state.subtitle.selectedId=second.id; rememberTimelineEdit(before,cloneSegments()); renderSubtitleSegments(); }
  function mergeSelectedSubtitles() { const segments=timelineSegments(), ids=state.subtitle?.selectedIds||[], chosen=segments.filter(item=>ids.includes(item.id)||item.id===state.subtitle.selectedId).sort((a,b)=>a.start-b.start); if(chosen.length<2 || chosen.some((item,index)=>index&&item.start<chosen[index-1].end)) return; const before=cloneSegments(), merged={...chosen[0],end:chosen[chosen.length-1].end,text:chosen.map(item=>item.text).join(" ")}; state.subtitle.captions.segments=segments.filter(item=>!chosen.includes(item)); state.subtitle.captions.segments.push(merged); state.subtitle.captions.segments.sort((a,b)=>a.start-b.start); state.subtitle.selectedId=merged.id; state.subtitle.selectedIds=[]; rememberTimelineEdit(before,cloneSegments()); renderSubtitleSegments(); }

  function repairedRenderTimeline() {
    const canvas = $(".subtitle-timeline-canvas");
    const track = $("#subtitle-track");
    const ruler = $("#subtitle-ruler");
    const video = $("#subtitle-preview");
    const duration = Number(video?.duration || state.subtitle?.asset?.duration || 0);
    if (!canvas || !track || !ruler || !state.subtitle || !Number.isFinite(duration) || duration <= 0) return;
    const zoom = Math.max(1, Number(state.subtitle.zoom) || 1);
    const width = Math.max(1, Math.floor(($(".subtitle-timeline-scroll")?.clientWidth || 1) * zoom));
    canvas.style.width = `${width}px`;
    const step = duration > 120 ? 30 : duration > 30 ? 10 : 5;
    ruler.innerHTML = "";
    for (let time = 0; time <= duration + 0.001; time += step) {
      const mark = document.createElement("span");
      mark.className = "subtitle-ruler-mark";
      mark.style.left = `${time / duration * 100}%`;
      mark.textContent = formatTime(time);
      ruler.append(mark);
    }
    track.innerHTML = "";
    state.subtitle.captions.segments.forEach((segment) => {
      const block = document.createElement("button");
      block.type = "button";
      block.className = "subtitle-block";
      block.dataset.timelineSegment = segment.id;
      block.innerHTML = `<i class="subtitle-resize left" data-edge="start" aria-label="Resize start"></i><span>${escape(segment.text || "Untitled segment")}</span><i class="subtitle-resize right" data-edge="end" aria-label="Resize end"></i>`;
      block.addEventListener("pointerdown", (event) => {
        if (event.button !== 0) return;
        const edge = event.target.closest(".subtitle-resize")?.dataset.edge || "move";
        const rect = canvas.getBoundingClientRect(), durationNow = duration, origin = subtitleTimeAt(event.clientX, rect.left, rect.width, durationNow), start = segment.start, end = segment.end, before = cloneSegments();
        let moved = false;
        block.setPointerCapture(event.pointerId);
        const move = (moveEvent) => {
          const delta = subtitleTimeAt(moveEvent.clientX, rect.left, rect.width, durationNow) - origin;
          const others = timelineSegments().filter(item=>item.id!==segment.id).sort((a,b)=>a.start-b.start);
          const previous = others.filter(item=>item.end<=start).at(-1), next = others.find(item=>item.start>=end), min=.05;
          if (edge === "start") segment.start=Math.max(previous?.end||0,Math.min(start+delta,end-min));
          else if (edge === "end") segment.end=Math.min(next?.start||durationNow,Math.max(end+delta,start+min));
          else { const nextStart=Math.max(previous?.end||0,Math.min(durationNow-(end-start),start+delta)); segment.start=nextStart; segment.end=nextStart+(end-start); }
          moved=true; block.style.left=`${segment.start/durationNow*100}%`; block.style.width=`${Math.max(.6,(segment.end-segment.start)/durationNow*100)}%`; subtitleMarkDirty("Unsaved timing changes");
        };
        const stop = () => { if (block.hasPointerCapture(event.pointerId)) block.releasePointerCapture(event.pointerId); block.removeEventListener("pointermove",move); block.removeEventListener("pointerup",stop); block.removeEventListener("pointercancel",stop); if(moved) rememberTimelineEdit(before,cloneSegments()); };
        block.addEventListener("pointermove",move); block.addEventListener("pointerup",stop); block.addEventListener("pointercancel",stop);
        event.preventDefault();
      });
      block.addEventListener("click", (event) => {
        if (event.target.closest(".subtitle-resize")) return;
        state.subtitle.selectedIds = event.shiftKey ? [...new Set([...(state.subtitle.selectedIds||[]),segment.id])] : [segment.id];
        state.subtitle.selectedId = segment.id;
        if (video) video.currentTime = segment.start;
        repairedRenderSegments();
      });
      track.append(block);
    });
    track.querySelectorAll("[data-timeline-segment]").forEach((block) => {
      const segment = state.subtitle.captions.segments.find((item) => item.id === block.dataset.timelineSegment);
      if (!segment) return;
      block.style.left = `${segment.start / duration * 100}%`;
      block.style.width = `${Math.max(0.6, (segment.end - segment.start) / duration * 100)}%`;
      block.classList.toggle("selected", state.subtitle.selectedId === segment.id);
    });
    const playhead = $("#subtitle-playhead") || (() => { const node = document.createElement("div"); node.id = "subtitle-playhead"; canvas.append(node); return node; })();
    playhead.style.left = `${Math.max(0, Math.min(duration, Number(video.currentTime) || 0)) / duration * 100}%`;
    text("#subtitle-timeline-time", `${formatTime(video.currentTime)} / ${formatTime(duration)}`);
  }

  function fitSubtitleRectangle(width, height, intrinsicWidth, intrinsicHeight) {
    if (![width, height, intrinsicWidth, intrinsicHeight].every(value => Number.isFinite(value) && value > 0)) return null;
    const scale = Math.min(width / intrinsicWidth, height / intrinsicHeight);
    const fittedWidth = intrinsicWidth * scale, fittedHeight = intrinsicHeight * scale;
    return {width:fittedWidth, height:fittedHeight, left:(width-fittedWidth)/2, top:(height-fittedHeight)/2};
  }

  function subtitleTimeAt(clientX, canvasLeft, canvasWidth, duration) {
    if (![clientX, canvasLeft, canvasWidth, duration].every(Number.isFinite) || canvasWidth <= 0 || duration <= 0) return 0;
    // getBoundingClientRect already includes the ancestor's scroll offset.
    return Math.max(0, Math.min(duration, (clientX-canvasLeft)/canvasWidth*duration));
  }

  function configureSubtitleWorkspace() {
    const panel = $(".subtitle-workspace-panel"), video = $("#subtitle-preview");
    const body = document.createElement("div"), footer = document.createElement("footer");
    body.className = "subtitle-inspector-body"; body.tabIndex = 0;
    body.setAttribute("aria-label", "Subtitle inspector controls");
    footer.className = "subtitle-inspector-footer";
    footer.append($("#subtitle-save-status"), $("#subtitle-save"));
    const tabs = panel.querySelector(".subtitle-inspector-tabs");
    [...panel.children].filter(node => node !== tabs).forEach(node => body.append(node));
    const captions = document.createElement("section");
    captions.dataset.subtitlePanel = "captions";
    [...body.children].filter(node => !node.dataset.subtitlePanel).forEach(node => captions.append(node));
    body.prepend(captions); panel.append(body, footer);
    const toolbar = $(".subtitle-timeline-toolbar");
    const tool = (id, label, handler) => { const button=document.createElement("button"); button.id=id; button.type="button"; button.className="subtitle-timeline-tool"; button.textContent=label; button.addEventListener("click",handler); toolbar?.insertBefore(button, $("#subtitle-fit")); return button; };
    tool("subtitle-undo","Undo",undoTimeline); tool("subtitle-redo","Redo",redoTimeline); tool("subtitle-add-timeline","Add",addSubtitleAtPlayhead); tool("subtitle-split","Split",splitSelectedSubtitle); tool("subtitle-merge","Merge",mergeSelectedSubtitles); tool("subtitle-delete-timeline","Delete",deleteSelectedSubtitle);
    tool("subtitle-zoom-out","−",()=>{state.subtitle.zoom=Math.max(1,(state.subtitle.zoom||1)-.25); $("#subtitle-zoom").value=state.subtitle.zoom; repairedRenderTimeline();});
    tool("subtitle-zoom-in","+",()=>{state.subtitle.zoom=Math.min(4,(state.subtitle.zoom||1)+.25); $("#subtitle-zoom").value=state.subtitle.zoom; repairedRenderTimeline();});
    const stage = video.parentElement, wrapper = document.createElement("div");
    wrapper.className = "subtitle-fitted-media";
    stage.append(wrapper); wrapper.append(video, $("#subtitle-overlay"));
    const fit = document.createElement("button"), aspect = document.createElement("span");
    fit.type = "button"; fit.className = "inspector-secondary"; fit.textContent = "Fit";
    aspect.id = "subtitle-aspect";
    $(".subtitle-preview-controls").append(fit, aspect);
    const resize = () => {
      const rect = fitSubtitleRectangle(stage.clientWidth, stage.clientHeight, video.videoWidth, video.videoHeight);
      wrapper.hidden = !rect;
      if (rect) {
        Object.entries(rect).forEach(([key,value]) => wrapper.style[key] = `${value}px`);
        aspect.textContent = `${video.videoWidth} × ${video.videoHeight} · ${(video.videoWidth/video.videoHeight).toFixed(3)}:1`;
      } else aspect.textContent = "Waiting for media";
      repairedRenderTimeline(); repairedUpdateOverlay();
    };
    fit.addEventListener("click", resize);
    video.addEventListener("loadedmetadata", () => { $("#subtitle-seek").max = 1; resize(); });
    video.addEventListener("emptied", resize);
    ["timeupdate", "seeking", "seeked", "pause"].forEach(event => video.addEventListener(event, repairedUpdateOverlay));
    if (typeof ResizeObserver !== "undefined") {
      state.previewObserver = new ResizeObserver(resize);
      state.previewObserver.observe(stage);
    }
    const scroll = $(".subtitle-timeline-scroll"), canvas = $(".subtitle-timeline-canvas");
    scroll.tabIndex = 0; scroll.setAttribute("aria-label", "Timeline horizontal scrolling");
    $("#subtitle-project-list").tabIndex = 0;
    canvas.addEventListener("click", event => {
      if (event.target.closest(".subtitle-block")) return;
      const rect = canvas.getBoundingClientRect();
      if (Number.isFinite(video.duration)) video.currentTime = subtitleTimeAt(event.clientX, rect.left, rect.width, video.duration);
    });
    scroll.addEventListener("wheel", event => {
      if (event.shiftKey && scroll.scrollWidth > scroll.clientWidth) {
        scroll.scrollLeft += event.deltaY || event.deltaX; event.preventDefault();
      }
    }, {passive:false});
    state.subtitle.selectedIds ||= [];
    const shortcut = (event) => {
      if (!$("#view-subtitle-studio")?.classList.contains("active")) return;
      if (["INPUT","TEXTAREA","SELECT"].includes(document.activeElement?.tagName)) return;
      const key=event.key.toLowerCase(), videoElement=$("#subtitle-preview"); let handled=true;
      if(key===" ") videoElement?.paused ? videoElement?.play() : videoElement?.pause();
      else if(key==="arrowleft") videoElement.currentTime=Math.max(0,videoElement.currentTime-.1);
      else if(key==="arrowright") videoElement.currentTime=Math.min(videoElement.duration||Infinity,videoElement.currentTime+.1);
      else if(key==="delete") deleteSelectedSubtitle();
      else if(event.ctrlKey && key==="z") undoTimeline();
      else if(event.ctrlKey && (key==="y" || (event.shiftKey&&key==="z"))) redoTimeline();
      else if(key==="s") splitSelectedSubtitle();
      else if(key==="f") { state.subtitle.zoom=1; $("#subtitle-zoom").value=1; repairedRenderTimeline(); }
      else if(key==="+") { state.subtitle.zoom=Math.min(4,(state.subtitle.zoom||1)+.25); repairedRenderTimeline(); }
      else if(key==="-") { state.subtitle.zoom=Math.max(1,(state.subtitle.zoom||1)-.25); repairedRenderTimeline(); }
      else handled=false;
      if(handled) event.preventDefault();
    };
    state.subtitle.shortcut = shortcut; window.addEventListener("keydown",shortcut);
    resize();
  }

  function repairedUpdateOverlay() {
    const video = $("#subtitle-preview");
    const overlay = $("#subtitle-overlay");
    const stage = $(".subtitle-fitted-media");
    const segments = state.subtitle?.captions?.segments || [];
    if (!video || !overlay || !stage) return;
    const active = segments.find((segment) => video.currentTime >= Number(segment.start) && video.currentTime < Number(segment.end) && String(segment.text || "").trim());
    const duration = Number.isFinite(video.duration) ? video.duration : 0;
    const clock = `${formatTime(video.currentTime)} / ${formatTime(duration)}`;
    text("#subtitle-time", clock); text("#subtitle-timeline-time", clock);
    const playhead = $("#subtitle-playhead");
    if (playhead) playhead.style.left = `${duration > 0 ? video.currentTime/duration*100 : 0}%`;
    if (!active || !video.videoWidth || !video.videoHeight || state.subtitle?.asset?.caption_burn_in === "burned") {
      overlay.textContent = "";
      return;
    }
    const videoRect = video.getBoundingClientRect();
    const stageRect = stage.getBoundingClientRect();
    const style = state.subtitle.captions.style || {};
    const align = Number(style.alignment || 2);
    const x = videoRect.left - stageRect.left + videoRect.width / 2;
    const margin = Math.min(videoRect.height/3, Math.max(0, Number(style.margin_v ?? 70))*videoRect.height/1920);
    const y = align >= 7 ? margin : align >= 4 ? videoRect.height/2 : videoRect.height-margin;
    overlay.textContent = active.text;
    overlay.style.left = `${x}px`;
    overlay.style.top = `${y}px`;
    overlay.style.bottom = "auto";
    overlay.style.right = "auto";
    overlay.style.width = "90%";
    overlay.style.maxHeight = `${Math.max(0,videoRect.height-2*margin)}px`;
    overlay.style.overflow = "hidden";
    overlay.style.transform = `translate(-50%, ${align >= 7 ? '0' : align >= 4 ? '-50%' : '-100%'})`;
    overlay.style.textAlign = ({0:'right',1:'left',2:'center'})[align%3];
    overlay.style.fontFamily = style.font_name || "Arial";
    overlay.style.fontSize = `${Math.max(12, Math.min(64, Number(style.font_size) || 42) * Math.max(.45, videoRect.width / 720))}px`;
    overlay.style.fontWeight = style.bold ? "700" : "400";
    overlay.style.fontStyle = style.italic ? "italic" : "normal";
    overlay.style.color = style.primary_color || "#ffffff";
    overlay.style.textShadow = `${Number(style.outline || 0)}px ${Number(style.outline || 0)}px ${Math.max(2, Number(style.shadow || 0) * 2)}px ${style.outline_color || "#000000"}`;
  }

  function init() {
    if (!verifyMarkup()) return;
    $$(".nav-item").forEach((button) => button.addEventListener("click", () => showView(button.dataset.section)));
    $$('[data-go]').forEach((button) => button.addEventListener("click", () => showView(button.dataset.go)));
    $$(".tab").forEach((button) => button.addEventListener("click", () => { state.mode = button.dataset.mode; switchSourceMode(); }));
    $$(".library-tab").forEach((button) => button.addEventListener("click", () => { $$(".library-tab").forEach((tab) => tab.classList.remove("active")); button.classList.add("active"); $("#library-projects")?.classList.toggle("hidden", button.dataset.libraryTab !== "projects"); $("#library-videos")?.classList.toggle("hidden", button.dataset.libraryTab !== "videos"); }));
    const refresh = $("#refresh-button"); if (refresh) refresh.addEventListener("click", () => { stopPolling(); loadWorkspace(); });
    const jobForm = $("#job-form"); if (jobForm) jobForm.addEventListener("submit", submitJob); else diag("error", "Generator form is unavailable on this page; refresh the application.");
    const exportEditsButton = $("#export-edits"); if (exportEditsButton) exportEditsButton.addEventListener("click", exportEdits);
    const fileInput = $("#file-input"); if (fileInput) fileInput.addEventListener("change", (event) => { if (event.target.files[0]) text("#file-label", event.target.files[0].name); });
    // Legacy startup contract: ensureFramingControl(); ensureLayoutControl(); ensureTrashView(); showView("dashboard"); loadWorkspace();
    renderSubtitleSegments = repairedRenderSegments;
    renderSubtitleTimeline = repairedRenderTimeline;
    updateSubtitleOverlay = repairedUpdateOverlay;
    window.addEventListener("resize", () => {
      repairedRenderTimeline();
      repairedUpdateOverlay();
    }, { passive: true });
    saveSubtitleState = repairedSaveSubtitleState;
    ensureFramingControl(); ensureLayoutControl(); ensureTrashView(); state.mediaInventoryLoading=true; showView((location.hash || "#dashboard").slice(1) || "dashboard"); loadWorkspace(); ensureProjectNameControl();
  }
  const renderStudioShellBase = renderStudioShell;
  function renderTrimStudioShell(shell) {
    shell.innerHTML = '<div class="subtitle-studio-grid"><aside class="subtitle-media-panel"><div class="studio-panel-heading"><span class="eyebrow">MEDIA</span><h3>Available clips</h3></div><div id="trim-project-list" class="subtitle-project-list"></div></aside><section class="subtitle-preview-panel"><div class="subtitle-preview-stage"><video id="trim-preview" preload="metadata" playsinline></video></div><div class="subtitle-preview-controls"><button id="trim-play" class="inspector-secondary" type="button">Play</button><button id="trim-replay" class="inspector-secondary" type="button">Replay</button><span id="trim-time">00:00 / 00:00</span><input id="trim-seek" type="range" min="0" max="1" step=".001" value="0" aria-label="Seek preview"></div></section><aside class="subtitle-workspace-panel"><span class="eyebrow violet">TRIM WORKSPACE</span><h3 id="trim-selected-name">No clip selected</h3><p id="trim-status">Select a clip</p><label>Start <input id="trim-start" class="text-input" type="number" step=".001"></label><label>End <input id="trim-end" class="text-input" type="number" step=".001"></label><p id="trim-duration">Selected duration: 00:00</p><button id="trim-set-start" class="inspector-secondary" type="button">Set start at playhead</button><button id="trim-set-end" class="inspector-secondary" type="button">Set end at playhead</button><button id="trim-reset" class="inspector-secondary" type="button">Reset trim</button><button id="trim-save" class="primary-button compact" type="button">Save trim</button></aside></div>';
    const list = $("#trim-project-list"), video = $("#trim-preview");
    const paint = () => { if (!list) return; list.innerHTML = state.mediaInventory.flatMap(p => (p.assets || []).map(a => `<button type="button" class="subtitle-asset${a.asset_id===state.selectedAssetId?" selected":""}" data-trim-project="${escape(p.project_id)}" data-trim-asset="${escape(a.asset_id)}"><span class="subtitle-thumb">${a.thumbnail_url?`<img src="${escape(a.thumbnail_url)}" alt="">`:"▣"}</span><span><strong>${escape(a.display_name)}</strong><small>${formatTime(a.duration)}</small></span></button>`)).join("") || '<div class="studio-empty">No available media found.</div>'; list.querySelectorAll("[data-trim-asset]").forEach(b => b.addEventListener("click", () => loadTrim(b.dataset.trimProject, b.dataset.trimAsset))); };
    const loadTrim = async (project, asset) => { state.selectedProjectId=project; state.selectedAssetId=asset; localStorage.setItem("clipping-studio.selected-project",project); localStorage.setItem("clipping-studio.selected-asset",asset); paint(); const [detail, saved] = await Promise.all([api(`/api/studios/projects/${encodeURIComponent(project)}/assets/${encodeURIComponent(asset)}`), api(`/api/studios/projects/${encodeURIComponent(project)}/assets/${encodeURIComponent(asset)}/trim`)]); state.trim={revision:saved.revision, duration:Number(saved.duration||detail.asset.duration||0), start:Number(saved.trim.start), end:Number(saved.trim.end), asset:detail.asset, dirty:false}; video.src=detail.asset.media_url; video.load(); $("#trim-selected-name").textContent=detail.asset.display_name; $("#trim-start").value=state.trim.start; $("#trim-end").value=state.trim.end; $("#trim-duration").textContent=`Selected duration: ${formatTime(state.trim.end-state.trim.start)} · Original: ${formatTime(state.trim.duration)}`; };
    paint();
    if (state.selectedProjectId && state.selectedAssetId) loadTrim(state.selectedProjectId, state.selectedAssetId).catch(e => $("#trim-status").textContent=`Unable to load media: ${e.message}`);
    $("#trim-play").onclick=()=>video.paused?video.play():video.pause(); $("#trim-replay").onclick=()=>{video.currentTime=state.trim?.start||0;video.play();}; $("#trim-seek").oninput=e=>{if(video.duration)video.currentTime=Number(e.target.value)*video.duration;}; video.ontimeupdate=()=>{if(state.trim && video.currentTime>=state.trim.end){video.pause();video.currentTime=state.trim.end;} $("#trim-time").textContent=`${formatTime(video.currentTime)} / ${formatTime(video.duration)}`;};
    ["trim-start","trim-end"].forEach(id => $("#"+id).onchange=e=>{const value=Number(e.target.value);if(!state.trim||!Number.isFinite(value))return;const start=id==="trim-start"?value:state.trim.start,end=id==="trim-end"?value:state.trim.end;if(start<0||end<=start||end>state.trim.duration){$("#trim-status").textContent="Invalid trim range";return;}state.trim.start=start;state.trim.end=end;state.trim.dirty=true;$("#trim-duration").textContent=`Selected duration: ${formatTime(end-start)} · Original: ${formatTime(state.trim.duration)}`;});
    $("#trim-reset").onclick=()=>{if(state.trim){state.trim.start=0;state.trim.end=state.trim.duration;state.trim.dirty=true;$("#trim-start").value=0;$("#trim-end").value=state.trim.duration;}}; $("#trim-set-start").onclick=()=>{if(state.trim){state.trim.start=Math.min(video.currentTime,state.trim.end-.001);$("#trim-start").value=state.trim.start;state.trim.dirty=true;}}; $("#trim-set-end").onclick=()=>{if(state.trim){state.trim.end=Math.max(video.currentTime,state.trim.start+.001);$("#trim-end").value=state.trim.end;state.trim.dirty=true;}}; $("#trim-save").onclick=async()=>{if(!state.trim?.dirty)return;try{const result=await api(`/api/studios/projects/${encodeURIComponent(state.selectedProjectId)}/assets/${encodeURIComponent(state.selectedAssetId)}/trim`,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision:state.trim.revision,trim:{start:state.trim.start,end:state.trim.end}})});state.trim.revision=result.revision;state.trim.dirty=false;$("#trim-status").textContent="Trim saved";}catch(e){$("#trim-status").textContent=`Save failed: ${e.message}`;}};
  }
  function wireSubtitleV1Controls() {
    const actions = $(".subtitle-workspace-panel .subtitle-actions");
    if (!actions || $("#subtitle-import-file")) return;
    const input=document.createElement("input"); input.type="file"; input.accept=".srt,.vtt,text/plain"; input.id="subtitle-import-file"; input.hidden=true; actions.append(input);
    const button=(id,label,cls="inspector-secondary")=>{const b=document.createElement("button");b.type="button";b.id=id;b.className=cls;b.textContent=label;actions.append(b);return b;};
    const importButton=button("subtitle-import","Import SRT/VTT"), srt=button("subtitle-export-srt","Export SRT"), vtt=button("subtitle-export-vtt","Export VTT"), ass=button("subtitle-export-ass","Export ASS"), render=button("subtitle-render-video","Render captioned video","primary-button compact");
    importButton.onclick=()=>input.click();
    input.onchange=async()=>{const file=input.files?.[0];if(!file||!state.subtitle)return;try{const form=new FormData();form.append("file",file);const result=await api(`/api/studios/projects/${encodeURIComponent(state.selectedProjectId)}/assets/${encodeURIComponent(state.selectedAssetId)}/subtitles/import`,{method:"POST",body:form});if(result.requires_confirmation&&!window.confirm("Replace the existing subtitle draft?")){input.value="";return;}state.subtitle.history?.undo?.push(JSON.parse(JSON.stringify(state.subtitle.captions.segments||[])));state.subtitle.history&&(state.subtitle.history.redo=[]);state.subtitle.captions.segments=result.segments;state.subtitle.dirty=true;renderSubtitleSegments();repairedRenderTimeline();text("#subtitle-caption-status",`Imported ${result.count} subtitle segments. Save changes to persist them.`);}catch(e){text("#subtitle-caption-status",`Import failed: ${e.message}`);}finally{input.value="";}};
    const stamp=(seconds,comma)=>{const ms=Math.max(0,Math.round(Number(seconds)*1000)),h=Math.floor(ms/3600000),m=Math.floor(ms%3600000/60000),s=Math.floor(ms%60000/1000),u=ms%1000;return `${String(h).padStart(2,"0")}:${String(m).padStart(2,"0")}:${String(s).padStart(2,"0")}${comma?",":"."}${String(u).padStart(3,"0")}`;};
    const download=(format)=>{const segs=state.subtitle?.captions?.segments||[];if(!segs.length){text("#subtitle-caption-status","Add or generate subtitles before exporting.");return;}let body="";if(format==="srt")body=segs.map((s,i)=>`${i+1}\n${stamp(s.start,true)} --> ${stamp(s.end,true)}\n${s.text}\n`).join("\n");else if(format==="vtt")body="WEBVTT\n\n"+segs.map(s=>`${stamp(s.start,false)} --> ${stamp(s.end,false)}\n${s.text}\n`).join("\n");else body="[Script Info]\nScriptType: v4.00+\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"+segs.map(s=>`Dialogue: 0,${stamp(s.start,false)},${stamp(s.end,false)},Default,,0,0,0,,${String(s.text).replace(/\n/g,"\\N")}`).join("\n");const url=URL.createObjectURL(new Blob([body],{type:"text/plain;charset=utf-8"}));const a=document.createElement("a");a.href=url;a.download=`${(state.subtitle.asset.display_name||"subtitles").replace(/[^a-z0-9_-]+/gi,"_")}.${format}`;a.click();URL.revokeObjectURL(url);text("#subtitle-caption-status",`${format.toUpperCase()} export downloaded from the current draft.`);};
    srt.onclick=()=>download("srt");vtt.onclick=()=>download("vtt");ass.onclick=()=>download("ass");
    render.onclick=async()=>{if(!state.subtitle||!state.subtitle.captions.segments.length){text("#subtitle-caption-status","Add or generate subtitles before rendering.");return;}if(state.subtitle.asset.caption_burn_in==="burned"&&!window.confirm("This asset already has burned captions. Continue and create another rendition?"))return;render.disabled=true;text("#subtitle-caption-status","Rendering captioned video…");try{const result=await api(`/api/jobs/${encodeURIComponent(state.subtitle.asset.job_id)}/captions`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({filename:state.subtitle.asset.filename,media_url:state.subtitle.asset.media_url,format:"both",burn:true,captions:state.subtitle.captions.segments,style:state.subtitle.captions.style||{}})});text("#subtitle-caption-status",result.burned_url?"Captioned video completed. Refresh Media Library to discover it.":"Caption sidecars completed; no video was returned.");}catch(e){text("#subtitle-caption-status",`Caption render failed: ${e.message}`);}finally{render.disabled=false;}};
  }
  function enhanceTrimStudio() {
    const trimPanel=$("#view-trim-studio .subtitle-workspace-panel");
    if(trimPanel&&!trimPanel.querySelector(".trim-inspector-body")){const body=document.createElement("div"),footer=document.createElement("div");body.className="trim-inspector-body";footer.className="trim-inspector-footer";[...trimPanel.children].forEach(node=>{if(node.matches(".eyebrow,#trim-selected-name"))return;if(node.id==="trim-status")footer.append(node);else body.append(node);});trimPanel.append(body,footer);}
    const trimVideo=$("#trim-preview");
    if(trimVideo){const syncDuration=()=>{if(!state.trim||!Number.isFinite(trimVideo.duration)||!trimVideo.duration)return;state.trim.duration=trimVideo.duration;if(state.trim.end>trimVideo.duration)state.trim.end=trimVideo.duration;$("#trim-end").value=state.trim.end.toFixed(3);$("#trim-duration").textContent=`Selected duration: ${formatTime(state.trim.end-state.trim.start)} · Original: ${formatTime(trimVideo.duration)}`;$("#trim-status").textContent="Trim loaded";};trimVideo.addEventListener("loadedmetadata",syncDuration);trimVideo.addEventListener("durationchange",syncDuration);}
    if(trimPanel&&!$("#trim-render")){const b=document.createElement("button");b.type="button";b.id="trim-render";b.className="primary-button compact";b.textContent="Render trimmed video";(trimPanel.querySelector(".trim-inspector-footer")||trimPanel).append(b);b.onclick=async()=>{if(!state.trim)return;b.disabled=true;$("#trim-status").textContent="Rendering trim…";try{const result=await api(`/api/jobs/${encodeURIComponent(state.trim.asset.job_id)}/export`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({edits:[{filename:state.trim.asset.filename,start:state.trim.start,end:state.trim.end,layout_mode:"solo_focus"}]})});$("#trim-status").textContent=result.clips?.length?"Trimmed video completed and registered in Media Library.":"Trim completed.";}catch(e){$("#trim-status").textContent=`Trim render failed: ${e.message}`;}finally{b.disabled=false;}};}
    const shell=$("#view-trim-studio .studio-shell"); if(!shell||$("#trim-timeline"))return; const timeline=document.createElement("section");timeline.id="trim-timeline";timeline.className="subtitle-timeline";timeline.innerHTML='<div class="subtitle-timeline-toolbar"><strong>Trim timeline</strong><button type="button" id="trim-fit">Fit</button><button type="button" id="trim-zoom-out">−</button><button type="button" id="trim-zoom-in">+</button><span id="trim-timeline-time">00:00 / 00:00</span></div><div class="subtitle-timeline-scroll"><div class="subtitle-timeline-canvas"><div id="trim-ruler" class="subtitle-ruler"></div><div class="subtitle-video-track">VIDEO</div><div id="trim-track" class="subtitle-track"><span id="trim-excluded-left" class="trim-excluded"></span><span id="trim-range-block" class="trim-range-block"></span><span id="trim-excluded-right" class="trim-excluded"></span><i id="trim-start-handle" class="trim-handle"></i><i id="trim-end-handle" class="trim-handle"></i><i id="trim-playhead" class="trim-playhead"></i></div></div></div>';shell.append(timeline);let zoom=1,drag=null;const track=$("#trim-track"),paint=()=>{const t=state.trim;if(!t||!track)return;const d=Math.max(0.001,t.duration),w=Math.max(720,900*zoom);timeline.style.setProperty("--timeline-width",`${w}px`);$("#trim-range-block").style.left=`${t.start/d*100}%`;$("#trim-range-block").style.width=`${(t.end-t.start)/d*100}%`;$("#trim-excluded-left").style.width=`${t.start/d*100}%`;$("#trim-excluded-right").style.left=`${t.end/d*100}%`;$("#trim-excluded-right").style.width=`${(d-t.end)/d*100}%`;$("#trim-start-handle").style.left=`${t.start/d*100}%`;$("#trim-end-handle").style.left=`${t.end/d*100}%`;const v=$("#trim-preview");$("#trim-playhead").style.left=`${(Number(v?.currentTime)||0)/d*100}%`;$("#trim-timeline-time").textContent=`${formatTime(v?.currentTime)} / ${formatTime(d)}`;};const time=e=>{const r=track.getBoundingClientRect(),scroll=track.parentElement.parentElement.scrollLeft||0;return Math.max(0,Math.min(state.trim?.duration||0,((e.clientX-r.left)+scroll)/Math.max(1,r.width)*Number(state.trim?.duration||0)));};track.onclick=e=>{if(drag||e.target!==track)return;const v=$("#trim-preview");if(v)v.currentTime=time(e);paint();};[ ["trim-start-handle","start"],["trim-end-handle","end"] ].forEach(([id,edge])=>$("#"+id).addEventListener("pointerdown",e=>{e.preventDefault();drag={edge,pointer:e.pointerId};e.currentTarget.setPointerCapture(e.pointerId);}));["pointermove","pointerup","pointercancel","lostpointercapture"].forEach(type=>track.addEventListener(type,e=>{if(!drag)return;if(type==="pointermove"){const value=time(e),t=state.trim;if(drag.edge==="start")t.start=Math.min(value,t.end-.01);else t.end=Math.max(value,t.start+.01);t.dirty=true;$("#trim-start").value=t.start.toFixed(3);$("#trim-end").value=t.end.toFixed(3);paint();}else drag=null;}));$("#trim-preview")?.addEventListener("timeupdate",paint);$("#trim-zoom-in").onclick=()=>{zoom=Math.min(8,zoom+.5);paint();};$("#trim-zoom-out").onclick=()=>{zoom=Math.max(1,zoom-.5);paint();};$("#trim-fit").onclick=()=>{zoom=1;paint();};paint();
  }
  function renderTrimStudioShellV2(shell) {
    shell.innerHTML='<div class="subtitle-studio-grid trim-v2-grid"><aside class="subtitle-media-panel"><div class="studio-panel-heading"><span class="eyebrow">MEDIA</span><h3>Available clips</h3></div><div id="trim-project-list" class="subtitle-project-list"></div></aside><section class="subtitle-preview-panel"><div class="subtitle-preview-stage"><video id="trim-preview" preload="metadata" playsinline></video><div id="trim-preview-state" class="subtitle-preview-state">Select a clip to preview.</div></div><div class="subtitle-preview-controls"><button id="trim-play" class="inspector-secondary" type="button">Play</button><button id="trim-replay" class="inspector-secondary" type="button">Replay</button><span id="trim-time">00:00 / 00:00</span><input id="trim-seek" type="range" min="0" max="1" step=".001" value="0" aria-label="Seek preview"></div></section><aside class="subtitle-workspace-panel trim-v2-inspector"><div class="trim-inspector-head"><span class="eyebrow violet">TRIM WORKSPACE</span><h3 id="trim-selected-name">No clip selected</h3></div><div class="trim-inspector-body"><p id="trim-status">Select a clip</p><p id="trim-original-duration">Original duration: —</p><label>Start timestamp<input id="trim-start" class="text-input" type="number" step=".001" disabled></label><label>End timestamp<input id="trim-end" class="text-input" type="number" step=".001" disabled></label><p id="trim-duration">Selected duration: —</p></div><div class="trim-inspector-footer"><span id="trim-save-status" class="subtitle-save-status">No unsaved changes</span><button id="trim-save" class="primary-button compact" type="button" disabled>Save trim</button><button id="trim-render" class="primary-button compact" type="button" disabled>Render trimmed video</button></div></aside></div><section id="trim-timeline" class="subtitle-timeline trim-v2-timeline"><div class="subtitle-timeline-toolbar"><strong>Trim timeline</strong><button id="trim-set-start" type="button" disabled>Set start</button><button id="trim-set-end" type="button" disabled>Set end</button><button id="trim-preview-range" type="button" disabled>Preview range</button><button id="trim-reset" type="button" disabled>Reset</button><button id="trim-fit" type="button">Fit</button><button id="trim-zoom-out" type="button">−</button><button id="trim-zoom-in" type="button">+</button><span id="trim-timeline-time">00:00 / 00:00</span></div><div class="subtitle-timeline-scroll"><div class="subtitle-timeline-canvas"><div id="trim-ruler" class="subtitle-ruler"></div><div class="subtitle-video-track">VIDEO</div><div id="trim-track" class="subtitle-track"><span id="trim-excluded-left" class="trim-excluded"></span><span id="trim-range-block" class="trim-range-block"></span><span id="trim-excluded-right" class="trim-excluded"></span><i id="trim-start-handle" class="trim-handle"></i><i id="trim-end-handle" class="trim-handle"></i><i id="trim-playhead" class="trim-playhead"></i></div></div></div></section>';
    refreshTrimMediaPanel();
    const video=$("#trim-preview"),track=$("#trim-track");let zoom=1,drag=null,rangePreview=false,request=0;
    const active=()=>Boolean(state.trim&&Number.isFinite(state.trim.duration)&&state.trim.duration>0);
    const setEnabled=(enabled)=>["trim-start","trim-end","trim-save","trim-render","trim-set-start","trim-set-end","trim-preview-range","trim-reset"].forEach(id=>{const n=$("#"+id);if(n)n.disabled=!enabled;});
    const ruler=()=>{const node=$("#trim-ruler"),d=state.trim?.duration||0;if(!node||!d)return;const step=d>120?30:d>60?10:d>20?5:1;node.innerHTML=Array.from({length:Math.floor(d/step)+1},(_,i)=>`<span style="position:absolute;left:${Math.min(100,i*step/d*100)}%">${formatTime(i*step)}</span>`).join("");};
    const paint=()=>{if(!active()||!track)return;const t=state.trim,d=t.duration,w=Math.max(720,900*zoom);$("#trim-timeline").style.setProperty("--timeline-width",`${w}px`);$("#trim-range-block").style.left=`${t.start/d*100}%`;$("#trim-range-block").style.width=`${(t.end-t.start)/d*100}%`;$("#trim-excluded-left").style.width=`${t.start/d*100}%`;$("#trim-excluded-right").style.left=`${t.end/d*100}%`;$("#trim-excluded-right").style.width=`${(d-t.end)/d*100}%`;$("#trim-start-handle").style.left=`${t.start/d*100}%`;$("#trim-end-handle").style.left=`${t.end/d*100}%`;$("#trim-playhead").style.left=`${Math.max(0,Math.min(d,video.currentTime))/d*100}%`;$("#trim-timeline-time").textContent=`${formatTime(video.currentTime)} / ${formatTime(d)}`;ruler();};
    const sync=()=>{if(!video||!Number.isFinite(video.duration)||!video.duration)return;const old=state.trim||{};state.trim={...(state.trim||{}),duration:video.duration,start:Math.min(Number(old.start)||0,video.duration-.001),end:Math.min(Number(old.end)||video.duration,video.duration),dirty:Boolean(old.dirty)};if(state.trim.end<=state.trim.start)state.trim={...state.trim,start:0,end:video.duration};$("#trim-original-duration").textContent=`Original duration: ${formatTime(video.duration)}`;$("#trim-end").value=state.trim.end.toFixed(3);$("#trim-duration").textContent=`Selected duration: ${formatTime(state.trim.end-state.trim.start)}`;$("#trim-status").textContent="Trim loaded";setEnabled(true);paint();};
    ["loadedmetadata","durationchange"].forEach(event=>video.addEventListener(event,sync));
    video.addEventListener("timeupdate",()=>{if(rangePreview&&active()&&video.currentTime>=state.trim.end-.02){video.pause();video.currentTime=state.trim.end;rangePreview=false;$("#trim-preview-range").textContent="Preview range";}$("#trim-time").textContent=`${formatTime(video.currentTime)} / ${formatTime(video.duration)}`;paint();});
    video.addEventListener("seeking",paint);video.addEventListener("seeked",paint);video.addEventListener("error",()=>$("#trim-preview-state").textContent="The selected media could not be loaded.");
    const toTime=e=>{const rect=track.getBoundingClientRect(),scroll=track.parentElement.parentElement.scrollLeft||0;return Math.max(0,Math.min(state.trim?.duration||0,((e.clientX-rect.left)+scroll)/Math.max(1,rect.width)*Number(state.trim?.duration||0)));};
    track.addEventListener("click",e=>{if(drag||e.target!==track||!active())return;video.currentTime=toTime(e);});
    [["trim-start-handle","start"],["trim-end-handle","end"]].forEach(([id,edge])=>$("#"+id).addEventListener("pointerdown",e=>{if(!active())return;e.preventDefault();drag={edge,id};e.currentTarget.setPointerCapture(e.pointerId);}));
    ["pointermove","pointerup","pointercancel","lostpointercapture"].forEach(type=>track.addEventListener(type,e=>{if(!drag)return;if(type==="pointermove"){const value=toTime(e),t=state.trim;if(drag.edge==="start")t.start=Math.min(value,t.end-.01);else t.end=Math.max(value,t.start+.01);t.dirty=true;$("#trim-start").value=t.start.toFixed(3);$("#trim-end").value=t.end.toFixed(3);$("#trim-duration").textContent=`Selected duration: ${formatTime(t.end-t.start)}`;$("#trim-save-status").textContent="Unsaved changes";paint();}else drag=null;}));
    const setBoundary=(edge)=>{if(!active())return;const t=state.trim;if(edge==="start")t.start=Math.min(video.currentTime,t.end-.01);else t.end=Math.max(video.currentTime,t.start+.01);t.dirty=true;$("#trim-start").value=t.start.toFixed(3);$("#trim-end").value=t.end.toFixed(3);$("#trim-duration").textContent=`Selected duration: ${formatTime(t.end-t.start)}`;$("#trim-save-status").textContent="Unsaved changes";paint();};
    $("#trim-set-start").onclick=()=>setBoundary("start");$("#trim-set-end").onclick=()=>setBoundary("end");$("#trim-preview-range").onclick=()=>{if(!active())return;if(rangePreview){rangePreview=false;video.pause();$("#trim-preview-range").textContent="Preview range";}else{rangePreview=true;video.currentTime=state.trim.start;video.play();$("#trim-preview-range").textContent="Stop preview";}};$("#trim-reset").onclick=()=>{if(!active())return;state.trim.start=0;state.trim.end=state.trim.duration;state.trim.dirty=true;$("#trim-save-status").textContent="Unsaved changes";$("#trim-start").value="0.000";$("#trim-end").value=state.trim.duration.toFixed(3);paint();};$("#trim-fit").onclick=()=>{zoom=1;paint();};$("#trim-zoom-in").onclick=()=>{zoom=Math.min(8,zoom+.5);paint();};$("#trim-zoom-out").onclick=()=>{zoom=Math.max(1,zoom-.5);paint();};$("#trim-play").onclick=()=>video.paused?video.play():video.pause();$("#trim-replay").onclick=()=>{video.currentTime=rangePreview?state.trim?.start||0:0;video.play();};$("#trim-seek").oninput=e=>{if(Number.isFinite(video.duration))video.currentTime=Number(e.target.value)*video.duration;};
    ["trim-start","trim-end"].forEach(id=>$("#"+id).addEventListener("change",e=>{if(!active())return;const value=Number(e.target.value),start=id==="trim-start"?value:state.trim.start,end=id==="trim-end"?value:state.trim.end;if(!Number.isFinite(value)||start<0||end<=start||end>state.trim.duration){$("#trim-status").textContent="Invalid trim range";return;}state.trim.start=start;state.trim.end=end;state.trim.dirty=true;$("#trim-save-status").textContent="Unsaved changes";paint();}));
    $("#trim-save").onclick=async()=>{if(!active()||!state.trim.dirty)return;const p=state.selectedProjectId,a=state.selectedAssetId,r=state.trim.revision;$("#trim-save").disabled=true;$("#trim-save-status").textContent="Saving…";try{const result=await api(`/api/studios/projects/${encodeURIComponent(p)}/assets/${encodeURIComponent(a)}/trim`,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision:r,trim:{start:state.trim.start,end:state.trim.end}})});if(p!==state.selectedProjectId||a!==state.selectedAssetId)return;state.trim.revision=result.revision;state.trim.dirty=false;$("#trim-save-status").textContent="Saved";}catch(error){$("#trim-save-status").textContent=`Save failed: ${error.message}`;}finally{$("#trim-save").disabled=false;}};
    $("#trim-render").onclick=async()=>{if(!active())return;$("#trim-render").disabled=true;$("#trim-status").textContent="Rendering trim…";try{const result=await api(`/api/jobs/${encodeURIComponent(state.trim.asset.job_id)}/export`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({edits:[{filename:state.trim.asset.filename,start:state.trim.start,end:state.trim.end,layout_mode:"solo_focus"}]})});$("#trim-status").textContent=result.clips?.length?"Trimmed video completed and registered.":"Trim completed.";}catch(error){$("#trim-status").textContent=`Render failed: ${error.message}`;}finally{$("#trim-render").disabled=false;}};
    setEnabled(false);paint();
  }

  function refreshTrimMediaPanel() {
    const list=$("#trim-project-list"); if(!list)return;
    const mediaPanel=list.closest(".subtitle-media-panel"); if(mediaPanel&&!$("#trim-media-search")){const search=document.createElement("input");search.id="trim-media-search";search.className="text-input";search.type="search";search.placeholder="Search clips";search.setAttribute("aria-label","Search clips");mediaPanel.insertBefore(search,list);search.addEventListener("input",refreshTrimMediaPanel);}
    if(state.mediaInventoryLoading&&!state.mediaInventoryLoaded){list.innerHTML='<div class="studio-empty">Loading available media…</div>';return;}
    if(state.mediaInventoryError&&!state.mediaInventory.length){list.innerHTML=`<div class="studio-empty">Media inventory unavailable. <button type="button" id="trim-retry-inventory" class="text-button">Retry</button><small>${escape(state.mediaInventoryError)}</small></div>`;$("#trim-retry-inventory")?.addEventListener("click",loadStudioInventory);return;}
    const query=$("#trim-media-search")?.value.toLowerCase()||"";const projects=state.mediaInventory.map(p=>({...p,assets:(p.assets||[]).filter(a=>!query||`${a.display_name} ${a.filename}`.toLowerCase().includes(query))})).filter(p=>p.assets.length);
    list.innerHTML=projects.length?projects.map(p=>`<section class="subtitle-project"><h4>${escape(p.display_name)}<small>${p.assets.length} clip${p.assets.length===1?"":"s"}</small></h4>${p.assets.map(a=>`<button type="button" class="subtitle-asset${a.asset_id===state.selectedAssetId?" selected":""}" data-trim-project="${escape(p.project_id)}" data-trim-asset="${escape(a.asset_id)}"><span class="subtitle-thumb">${a.thumbnail_url?`<img src="${escape(a.thumbnail_url)}" alt="">`:"▣"}</span><span><strong>${escape(a.display_name)}</strong><small>${escape(a.asset_kind)} · ${formatTime(a.duration)}</small></span></button>`).join("")}</section>`).join(""):'<div class="studio-empty">No available media found.</div>';
    list.querySelectorAll("[data-trim-asset]").forEach(button=>button.addEventListener("click",()=>{const project=button.dataset.trimProject,asset=button.dataset.trimAsset;state.selectedProjectId=project;state.selectedAssetId=asset;localStorage.setItem("clipping-studio.selected-project",project);localStorage.setItem("clipping-studio.selected-asset",asset);refreshTrimMediaPanel();const video=$("#trim-preview");video?.pause();state.trimRequest=(state.trimRequest||0)+1;const request=state.trimRequest;Promise.all([api(`/api/studios/projects/${encodeURIComponent(project)}/assets/${encodeURIComponent(asset)}`),api(`/api/studios/projects/${encodeURIComponent(project)}/assets/${encodeURIComponent(asset)}/trim`)]).then(([detail,saved])=>{if(request!==state.trimRequest)return;state.trim={revision:saved.revision,duration:Number(saved.duration||detail.asset.duration||0),start:Number(saved.trim.start),end:Number(saved.trim.end),asset:detail.asset,dirty:false};if(video){video.removeAttribute("src");video.load();video.src=detail.asset.media_url;video.load();}$("#trim-selected-name").textContent=detail.asset.display_name;$("#trim-status").textContent="Loading media metadata…";$("#trim-start").value=state.trim.start.toFixed(3);$("#trim-end").value=state.trim.end.toFixed(3);$("#trim-duration").textContent=`Selected duration: ${formatTime(state.trim.end-state.trim.start)} · Original: ${formatTime(state.trim.duration)}`;}).catch(error=>{if(request===state.trimRequest)$("#trim-status").textContent=`Unable to load selected media: ${error.message}`;});}));
  }
  function renderLayoutStudioShell(shell){
    shell.innerHTML='<div class="subtitle-studio-grid layout-v1-grid"><aside class="subtitle-media-panel"><div class="studio-panel-heading"><span class="eyebrow">MEDIA</span><h3>Available clips</h3></div><div id="layout-project-list" class="subtitle-project-list"></div></aside><section class="subtitle-preview-panel"><div id="layout-canvas" class="layout-output-canvas"><video id="layout-preview" preload="metadata" playsinline></video></div><div class="subtitle-preview-controls"><button id="layout-play" class="inspector-secondary" type="button">Play</button><button id="layout-replay" class="inspector-secondary" type="button">Replay</button><span id="layout-time">00:00 / 00:00</span><input id="layout-seek" type="range" min="0" max="1" step=".001" value="0" aria-label="Seek preview"></div></section><aside class="subtitle-workspace-panel layout-inspector"><div><span class="eyebrow violet">LAYOUT WORKSPACE</span><h3 id="layout-selected-name">No clip selected</h3></div><div class="trim-inspector-body"><p id="layout-status">Select a clip</p><label>Aspect ratio<select id="layout-aspect" class="text-input"><option value="9:16">9:16 · 1080×1920</option><option value="16:9">16:9 · 1920×1080</option><option value="1:1">1:1 · 1080×1080</option><option value="4:5">4:5 · 1080×1350</option></select></label><label>Framing<select id="layout-framing" class="text-input"><option value="fit">Fit</option><option value="fill">Fill</option><option value="manual">Manual</option></select></label><label>Scale<input id="layout-scale" class="text-input" type="number" min=".1" max="4" step=".01" value="1"></label><label>Horizontal position<input id="layout-x" class="text-input" type="number" min="-1" max="1" step=".01" value="0"></label><label>Vertical position<input id="layout-y" class="text-input" type="number" min="-1" max="1" step=".01" value="0"></label><label>Background<select id="layout-background" class="text-input"><option value="black">Black</option><option value="solid">Solid color</option></select></label><input id="layout-color" type="color" value="#000000"><button id="layout-center" class="inspector-secondary" type="button">Center</button><button id="layout-reset" class="inspector-secondary" type="button">Reset framing</button></div><div class="trim-inspector-footer"><span id="layout-save-status" class="subtitle-save-status">No unsaved changes</span><button id="layout-save" class="primary-button compact" type="button" disabled>Save Layout</button><button id="layout-render" class="primary-button compact" type="button" disabled>Render Layout Video</button></div></aside></div><section class="subtitle-timeline layout-timeline"><div class="subtitle-timeline-toolbar"><strong>Timeline</strong><button id="layout-fit" type="button">Fit</button><span id="layout-timeline-time">00:00 / 00:00</span></div><div class="subtitle-timeline-scroll"><div class="subtitle-timeline-canvas"><div class="subtitle-ruler"></div><div class="subtitle-video-track">VIDEO</div><div id="layout-track" class="subtitle-track"><i id="layout-playhead" class="trim-playhead"></i></div></div></div></section>';
    const video=$("#layout-preview"),canvas=$("#layout-canvas");let request=0;const dimensions={"9:16":[1080,1920],"16:9":[1920,1080],"1:1":[1080,1080],"4:5":[1080,1350]};const paint=()=>{const ratio=dimensions[$("#layout-aspect").value]||dimensions["9:16"];canvas.style.aspectRatio=`${ratio[0]}/${ratio[1]}`;const framing=$("#layout-framing").value,scale=Number($("#layout-scale").value)||1;video.style.objectFit=framing==="fill"?"cover":"contain";video.style.transform=`translate(${Number($("#layout-x").value||0)*10}%,${Number($("#layout-y").value||0)*10}%) scale(${scale})`;canvas.style.background=$("#layout-background").value==="solid"?$("#layout-color").value:"#05070b";if(video.duration)$("#layout-playhead").style.left=`${video.currentTime/video.duration*100}%`;};const dirty=()=>{$("#layout-save-status").textContent="Unsaved changes";paint();};["layout-aspect","layout-framing","layout-scale","layout-x","layout-y","layout-background","layout-color"].forEach(id=>$("#"+id).addEventListener("input",dirty));$("#layout-center").onclick=()=>{$("#layout-x").value=0;$("#layout-y").value=0;dirty();};$("#layout-reset").onclick=()=>{$("#layout-framing").value="fit";$("#layout-scale").value=1;$("#layout-x").value=0;$("#layout-y").value=0;dirty();};$("#layout-fit").onclick=()=>{$("#layout-framing").value="fit";$("#layout-scale").value=1;paint();};video.addEventListener("loadedmetadata",paint);video.addEventListener("timeupdate",()=>{$("#layout-time").textContent=`${formatTime(video.currentTime)} / ${formatTime(video.duration)}`;$("#layout-timeline-time").textContent=`${formatTime(video.currentTime)} / ${formatTime(video.duration)}`;paint();});$("#layout-play").onclick=()=>video.paused?video.play():video.pause();$("#layout-replay").onclick=()=>{video.currentTime=0;video.play();};$("#layout-seek").oninput=e=>{if(video.duration)video.currentTime=Number(e.target.value)*video.duration;};
    const list=$("#layout-project-list"),renderList=()=>{list.innerHTML=state.mediaInventory.flatMap(p=>(p.assets||[]).map(a=>`<button type="button" class="subtitle-asset${a.asset_id===state.selectedAssetId?" selected":""}" data-layout-project="${escape(p.project_id)}" data-layout-asset="${escape(a.asset_id)}"><span class="subtitle-thumb">${a.thumbnail_url?`<img src="${escape(a.thumbnail_url)}" alt="">`:"▣"}</span><span><strong>${escape(a.display_name)}</strong><small>${formatTime(a.duration)}</small></span></button>`)).join("")||'<div class="studio-empty">No available media found.</div>';list.querySelectorAll("[data-layout-asset]").forEach(b=>b.onclick=async()=>{const p=b.dataset.layoutProject,a=b.dataset.layoutAsset;state.selectedProjectId=p;state.selectedAssetId=a;refreshLayoutList();const r=++request;video.pause();try{const [detail,saved]=await Promise.all([api(`/api/studios/projects/${encodeURIComponent(p)}/assets/${encodeURIComponent(a)}`),api(`/api/studios/projects/${encodeURIComponent(p)}/assets/${encodeURIComponent(a)}/layout`)]);if(r!==request)return;state.layout={revision:saved.revision,asset:detail.asset,settings:saved.layout,dirty:false};video.src=detail.asset.media_url;video.load();$("#layout-selected-name").textContent=detail.asset.display_name;hydrate();}catch(e){$("#layout-status").textContent=`Unable to load media: ${e.message}`;}});};const refreshLayoutList=()=>renderList();const hydrate=()=>{const s=state.layout.settings;Object.entries({"layout-aspect":s.aspect_ratio,"layout-framing":s.framing,"layout-scale":s.scale,"layout-x":s.position_x,"layout-y":s.position_y,"layout-background":s.background,"layout-color":s.background_color}).forEach(([id,value])=>{if($("#"+id))$("#"+id).value=value;});$("#layout-status").textContent="Layout loaded";$("#layout-save").disabled=false;$("#layout-render").disabled=false;paint();};renderList();refreshTrimMediaPanel();
    $("#layout-save").onclick=async()=>{if(!state.layout?.dirty)return;const p=state.selectedProjectId,a=state.selectedAssetId;try{const result=await api(`/api/studios/projects/${encodeURIComponent(p)}/assets/${encodeURIComponent(a)}/layout`,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision:state.layout.revision,layout:{aspect_ratio:$("#layout-aspect").value,framing:$("#layout-framing").value,scale:Number($("#layout-scale").value),position_x:Number($("#layout-x").value),position_y:Number($("#layout-y").value),background:$("#layout-background").value,background_color:$("#layout-color").value}})});state.layout.revision=result.revision;state.layout.dirty=false;$("#layout-save-status").textContent="Saved";}catch(e){$("#layout-save-status").textContent=`Save failed: ${e.message}`;}};$("#layout-render").onclick=async()=>{if(!state.layout)return;$("#layout-render").disabled=true;$("#layout-status").textContent="Rendering layout…";try{const mode=$("#layout-framing").value==="fill"?"solo_focus":"solo_focus";const result=await api(`/api/jobs/${encodeURIComponent(state.layout.asset.job_id)}/export`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({edits:[{filename:state.layout.asset.filename,start:0,end:Number(state.layout.asset.duration),layout_mode:mode}]})});$("#layout-status").textContent=result.clips?.length?"Layout video completed and registered.":"Layout render completed.";}catch(e){$("#layout-status").textContent=`Render failed: ${e.message}`;}finally{$("#layout-render").disabled=false;}};
  }
  function patchLayoutRenderButton(){const b=$("#layout-render");if(!b||b.dataset.v1wired)return;b.dataset.v1wired="1";const video=$("#layout-preview"),canvas=$("#layout-canvas"),stage=$("#view-layout-studio .subtitle-preview-stage");const fitPreview=()=>{if(!canvas||!stage)return;const ratio=({"9:16":1080/1920,"16:9":1920/1080,"1:1":1,"4:5":1080/1350})[$("#layout-aspect")?.value]||9/16;const sw=stage.clientWidth,sh=stage.clientHeight;if(sw<=0||sh<=0){requestAnimationFrame(fitPreview);return;}const w=Math.max(1,Math.min(sw,sh*ratio)),h=Math.max(1,w/ratio);canvas.style.width=`${w}px`;canvas.style.height=`${h}px`;canvas.style.minWidth="1px";canvas.style.minHeight="1px";canvas.style.margin="auto";if(video){video.style.display="block";video.style.width="100%";video.style.height="100%";video.style.visibility="visible";}};const resize=typeof ResizeObserver!=="undefined"?new ResizeObserver(fitPreview):null;resize?.observe(stage);window.addEventListener("resize",fitPreview,{passive:true});video?.addEventListener("loadedmetadata",()=>{text("#layout-time",`00:00 / ${formatTime(video.duration)}`);$("#layout-seek").max=video.duration||1;$("#layout-preview-state")?.classList.add("hidden");fitPreview();});fitPreview();["layout-aspect","layout-framing","layout-scale","layout-x","layout-y","layout-background","layout-color"].forEach(id=>$("#"+id)?.addEventListener("input",()=>{if(state.layout){state.layout.dirty=true;$("#layout-save-status").textContent="Unsaved changes";}fitPreview();}));b.onclick=async()=>{if(!state.layout)return;b.disabled=true;$("#layout-status").textContent="Rendering layout…";try{const p=state.selectedProjectId,a=state.selectedAssetId,result=await api(`/api/studios/projects/${encodeURIComponent(p)}/assets/${encodeURIComponent(a)}/layout/render`,{method:"POST"});$("#layout-status").textContent=result.status==="completed"?"Layout video completed and registered.":"Layout render failed";loadStudioInventory();}catch(e){$("#layout-status").textContent=`Render failed: ${e.message}`;}finally{b.disabled=false;}};}
  function refreshLayoutMediaPanel(){const list=$("#layout-project-list");if(!list)return;if(state.mediaInventoryLoading&&!state.mediaInventoryLoaded){list.innerHTML='<div class="studio-empty">Loading available media…</div>';return;}if(state.mediaInventoryError&&!state.mediaInventory.length){list.innerHTML=`<div class="studio-empty">Media inventory unavailable. <button type="button" id="layout-retry-inventory" class="text-button">Retry</button></div>`;$("#layout-retry-inventory")?.addEventListener("click",loadStudioInventory);return;}const projects=state.mediaInventory.map(p=>({...p,assets:(p.assets||[])})).filter(p=>p.assets.length);list.innerHTML=projects.length?projects.map(p=>`<section class="subtitle-project"><h4>${escape(p.display_name)}<small>${p.assets.length} clip${p.assets.length===1?"":"s"}</small></h4>${p.assets.map(a=>`<button type="button" class="subtitle-asset${a.asset_id===state.selectedAssetId?" selected":""}" data-layout-project="${escape(p.project_id)}" data-layout-asset="${escape(a.asset_id)}"><span class="subtitle-thumb">${a.thumbnail_url?`<img src="${escape(a.thumbnail_url)}" alt="">`:"▣"}</span><span><strong>${escape(a.display_name)}</strong><small>${escape(a.asset_kind)} · ${formatTime(a.duration)}</small></span></button>`).join("")}</section>`).join(""):'<div class="studio-empty">No available media found.</div>';list.querySelectorAll("[data-layout-asset]").forEach(b=>b.onclick=()=>{const p=b.dataset.layoutProject,a=b.dataset.layoutAsset;state.selectedProjectId=p;state.selectedAssetId=a;localStorage.setItem("clipping-studio.selected-project",p);localStorage.setItem("clipping-studio.selected-asset",a);refreshLayoutMediaPanel();$("#layout-preview")?.pause();const detailRequest=++state.layoutRequest;Promise.all([api(`/api/studios/projects/${encodeURIComponent(p)}/assets/${encodeURIComponent(a)}`),api(`/api/studios/projects/${encodeURIComponent(p)}/assets/${encodeURIComponent(a)}/layout`)]).then(([detail,saved])=>{if(detailRequest!==state.layoutRequest)return;state.layout={revision:saved.revision,asset:detail.asset,settings:saved.layout,dirty:false};const video=$("#layout-preview");video.src=detail.asset.media_url;video.load();$("#layout-selected-name").textContent=detail.asset.display_name;$("#layout-status").textContent="Layout loaded";$("#layout-save").disabled=false;$("#layout-render").disabled=false;}).catch(e=>{if(detailRequest===state.layoutRequest)$("#layout-status").textContent=`Unable to load media: ${e.message}`;});});}
  function wireLayoutSourceFallback(){const list=$("#layout-project-list"),video=$("#layout-preview");if(!list||list.dataset.sourceWired)return;list.dataset.sourceWired="1";list.addEventListener("click",async event=>{const button=event.target.closest("[data-layout-asset]");if(!button)return;const project=button.dataset.layoutProject,asset=button.dataset.layoutAsset;try{const detail=await api(`/api/studios/projects/${encodeURIComponent(project)}/assets/${encodeURIComponent(asset)}`);if(state.selectedProjectId===project&&state.selectedAssetId===asset&&video){video.pause();video.src=detail.asset.media_url;video.load();$("#layout-selected-name").textContent=detail.asset.display_name;$("#layout-status").textContent="Loading media metadata…";}}catch(error){$("#layout-status").textContent=`Media load failed: ${error.message}`;}});}
  async function loadLayoutAssetAuthoritative(project, asset) {
    const video = $("#layout-preview");
    if (!video) return;
    state.selectedProjectId = project;
    state.selectedAssetId = asset;
    localStorage.setItem("clipping-studio.selected-project", project);
    localStorage.setItem("clipping-studio.selected-asset", asset);
    state.layoutRequest = (state.layoutRequest || 0) + 1;
    const request = state.layoutRequest;
    video.pause();
    video.removeAttribute("src");
    video.load();
    $("#layout-save").disabled = true;
    $("#layout-render").disabled = true;
    $("#layout-selected-name").textContent = "Loading clip…";
    $("#layout-status").textContent = "Loading clip…";
    refreshLayoutMediaPanel();
    try {
      const [detail, saved] = await Promise.all([
        api(`/api/studios/projects/${encodeURIComponent(project)}/assets/${encodeURIComponent(asset)}`),
        api(`/api/studios/projects/${encodeURIComponent(project)}/assets/${encodeURIComponent(asset)}/layout`)
      ]);
      if (request !== state.layoutRequest || project !== state.selectedProjectId || asset !== state.selectedAssetId) return;
      if (!detail.asset || !detail.asset.media_url) throw new Error("Selected asset has no playable media URL");
      state.layout = {revision: saved.revision, asset: detail.asset, settings: saved.layout, dirty: false};
      const source = new URL(detail.asset.media_url, window.location.href).href;
      video.src = source;
      video.load();
      $("#layout-selected-name").textContent = detail.asset.display_name;
      $("#layout-status").textContent = "Loading media metadata…";
      ["layout-save", "layout-render"].forEach(id => { const button = $("#" + id); if (button) button.disabled = false; });
      window.dispatchEvent(new Event("layout-asset-ready"));
      refreshLayoutMediaPanel();
    } catch (error) {
      if (request !== state.layoutRequest) return;
      state.layout = null;
      $("#layout-selected-name").textContent = "Unable to load clip";
      $("#layout-status").textContent = `Media load failed: ${error.message}`;
    }
  }
  function installAuthoritativeLayoutSelection() {
    const list = $("#layout-project-list");
    if (!list || list.dataset.authoritativeSelection) return;
    list.dataset.authoritativeSelection = "1";
    list.addEventListener("click", event => {
      const button = event.target.closest("[data-layout-asset]");
      if (!button || !list.contains(button)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      loadLayoutAssetAuthoritative(button.dataset.layoutProject, button.dataset.layoutAsset);
    }, true);
  }
  const renderSubtitleInventoryBase=renderSubtitleInventory; renderSubtitleInventory=function(){renderSubtitleInventoryBase();refreshTrimMediaPanel();refreshLayoutMediaPanel();wireLayoutSourceFallback();installAuthoritativeLayoutSelection();};
  renderStudioShell = function(name) { if (name === "trim-studio") { const shell=document.querySelector("#view-trim-studio .studio-shell"); if(shell){renderTrimStudioShellV2(shell);} return; } if(name === "layout-studio"){const shell=document.querySelector("#view-layout-studio .studio-shell");if(shell){renderLayoutStudioShell(shell);patchLayoutRenderButton();refreshLayoutMediaPanel();wireLayoutSourceFallback();installAuthoritativeLayoutSelection();}return;} renderStudioShellBase(name); if(name === "subtitle-studio") wireSubtitleV1Controls(); };
  const renderStudioShellBeforeAudio = renderStudioShell;
  function renderAudioStudioShell(shell) {
    shell.innerHTML = '<div class="subtitle-studio-grid audio-v1-grid"><aside class="subtitle-media-panel"><h3>Videos</h3><input id="audio-video-search" class="text-input" type="search" placeholder="Search clips"><div id="audio-video-list" class="subtitle-project-list"></div><h3>Audio Library</h3><input id="audio-import" type="file" accept=".mp3,.wav,.m4a,.aac,.flac,.ogg"><div id="audio-library-list" class="subtitle-project-list"></div></aside><section class="subtitle-preview-panel"><div class="subtitle-preview-stage"><video id="audio-preview" preload="metadata" playsinline></video></div><div class="subtitle-preview-controls"><button id="audio-play" type="button">Play</button><button id="audio-replay" type="button">Replay</button><span id="audio-time">00:00 / 00:00</span><input id="audio-seek" type="range" min="0" max="1" step=".001" value="0"></div><p id="audio-status">Select a video.</p></section><aside class="subtitle-workspace-panel layout-inspector"><h3 id="audio-selected-name">No clip selected</h3><div class="trim-inspector-body"><label>Track name<input id="audio-track-name" value="Audio"></label><label>Volume %<input id="audio-volume" type="number" min="0" max="200" value="100"></label><label>Timeline start<input id="audio-start" type="number" min="0" step=".001" value="0"></label><label>Source trim start<input id="audio-source-start" type="number" min="0" step=".001" value="0"></label><label>Source trim end<input id="audio-source-end" type="number" min=".001" step=".001" value="1"></label></div><div class="trim-inspector-footer"><span id="audio-save-status">No unsaved changes</span><button id="audio-save" type="button" disabled>Save Audio</button></div></aside><section class="subtitle-timeline audio-timeline"><div class="subtitle-timeline-toolbar"><strong>Audio timeline</strong><span id="audio-timeline-time">00:00 / 00:00</span></div><div class="subtitle-timeline-scroll"><div class="subtitle-timeline-canvas"><div id="audio-tracks"></div></div></div></section></div>';
    const video=$("#audio-preview"), list=$("#audio-video-list");
    const render=()=>{list.innerHTML=state.mediaInventory.flatMap(p=>(p.assets||[]).map(a=>`<button type="button" class="subtitle-asset${a.asset_id===state.selectedAssetId?" selected":""}" data-audio-project="${escape(p.project_id)}" data-audio-asset="${escape(a.asset_id)}"><strong>${escape(a.display_name)}</strong><small>${formatTime(a.duration)}</small></button>`)).join("")||'<div class="studio-empty">No available media found.</div>';};
    const select=async(p,a)=>{state.selectedProjectId=p;state.selectedAssetId=a;render();try{const [detail,saved]=await Promise.all([api(`/api/studios/projects/${encodeURIComponent(p)}/assets/${encodeURIComponent(a)}`),api(`/api/studios/projects/${encodeURIComponent(p)}/assets/${encodeURIComponent(a)}/audio`)]);state.audio=saved.audio;state.audioRevision=saved.revision;video.src=detail.asset.media_url;video.load();$("#audio-selected-name").textContent=detail.asset.display_name;$("#audio-status").textContent="Video loaded";$("#audio-save").disabled=false;}catch(e){$("#audio-status").textContent=`Unable to load media: ${e.message}`;}};
    list.addEventListener("click",e=>{const b=e.target.closest("[data-audio-asset]");if(b)select(b.dataset.audioProject,b.dataset.audioAsset);}); $("#audio-video-search").addEventListener("input",render); render();
    video.addEventListener("loadedmetadata",()=>$("#audio-seek").max=video.duration||1); video.addEventListener("timeupdate",()=>{$("#audio-time").textContent=`${formatTime(video.currentTime)} / ${formatTime(video.duration)}`;$("#audio-timeline-time").textContent=$("#audio-time").textContent;}); $("#audio-play").onclick=()=>video.paused?video.play():video.pause(); $("#audio-replay").onclick=()=>{video.currentTime=0;video.play();}; $("#audio-seek").oninput=e=>{if(video.duration)video.currentTime=Number(e.target.value)*video.duration;};
    $("#audio-save").onclick=async()=>{try{const r=await api(`/api/studios/projects/${encodeURIComponent(state.selectedProjectId)}/assets/${encodeURIComponent(state.selectedAssetId)}/audio`,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({revision:state.audioRevision,audio:state.audio||{tracks:[]}})});state.audioRevision=r.revision;$("#audio-save-status").textContent="Saved";}catch(e){$("#audio-save-status").textContent=`Save failed: ${e.message}`;}};
  }
  renderStudioShell=function(name){if(name==="audio-studio"){const shell=document.querySelector("#view-audio-studio .studio-shell");if(shell)renderAudioStudioShell(shell);return;}renderStudioShellBeforeAudio(name);};
  init();
})();
