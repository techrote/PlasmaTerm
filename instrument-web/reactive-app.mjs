/* PlasmaTerm reactive evaluator. Local assets only. GPL-3.0. */
import {compileReactive, validateLayers, KINDS, STATEFUL, BOUNDS, DYNAMICS_BOUNDS, DYNAMICS_DEFAULTS} from "./reactive-fields.mjs";
import {compileModulation, validateSceneModulation, validateChannels, PARAMETER_BOUNDS, EMPTY_MODULATION} from "./reactive-modulation.mjs";
import {validateDocument} from "./reactive-document.mjs";
import {quantizeFrame, blendFrames, resampleCells} from "./reactive-presentation.mjs";

const $=id=>document.getElementById(id), clone=value=>JSON.parse(JSON.stringify(value));
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v)), TAU=2*Math.PI;
const cv=$("canvas"),ctx=cv.getContext("2d",{alpha:false}),cells=document.createElement("canvas"),cellctx=cells.getContext("2d",{alpha:false});
const scope=$("signal-scope"),scopectx=scope.getContext("2d");
const SIGNAL_COLORS=["#a3e9cd","#e7bc7c","#9fbff5","#d6a4dc","#e7a796","#76cfdd"];
const reduced=matchMedia("(prefers-reduced-motion: reduce)");
let doc=null,render=null,modulators=[],current=0,layerIndex=0,t=0,speed=1,depth=1,paused=reduced.matches,dirty=true;
let lastAnimation=null,lastSubmit=null,pendingDt=0,lastStats=0,submitted=0,submissionStart=performance.now(),submittedFps=0;
let cols=120,rows=40,wantedCols=120,wantedRows=40,lastFrame=null,lastCols=120,lastRows=40,morph=null;
let renderMs=0,renderAverage=0,overBudget=0,underBudget=0,lastDiagnostics={signals:{},clamped:0};
let histories=new Map(),lastSignalSample=-1,edited=false,errorCount=0,ready=false;
let external={connected:false,token:"",channels:{},stale:true,age_ms:null,sequence:null,failures:0},pollTimer=null,pollAbort=null;
let controlGeneration=0;
let demoMode="off",demoStart=0,recordedDemo=null,demoRequest=0;
let mediaRecorder=null,recordTimer=null;

function status(message,error=false){$("status").textContent=message;$("status").classList.toggle("error",error);}
function element(tag,className,text){const n=document.createElement(tag);if(className)n.className=className;if(text!==undefined)n.textContent=text;return n;}
function currentScene(){return doc.scenes[current];}
function modConfig(scene=currentScene()){return scene.modulation||clone(EMPTY_MODULATION);}
function clockText(seconds){const minutes=Math.floor(seconds/60),rest=seconds-minutes*60;return String(minutes).padStart(2,"0")+":"+rest.toFixed(1).padStart(4,"0");}
function refreshDocument(){if(doc)$("document-editor").value=JSON.stringify(doc,null,2);}
function markEdited(message="Composition updated"){
 edited=true;dirty=true;$("edited").textContent="Edited";$("edited").classList.add("changed");
 if(document.activeElement!==$("document-editor"))refreshDocument();
 status(message);
}
function download(blob,name){
 const url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
}
function exportDocument(){if(doc)download(new Blob([JSON.stringify(doc,null,2)+"\n"],{type:"application/json"}),"plasmaterm-reactive.json");}
function captureMorph(){if(paused){morph=null;return;}if(lastFrame)morph={rgb:lastFrame.slice(),cols:lastCols,rows:lastRows,elapsed:0};}
function ensureReactive(){
 if(doc.version===2)return;
 const candidate=clone(doc);candidate.version=2;
 candidate.scenes=candidate.scenes.map((s,i)=>({...s,description:"Imported v1 composition; original field parameters retained.",seed:i,modulation:clone(EMPTY_MODULATION)}));
 validateDocument(candidate);doc=candidate;render=compileReactive(doc);modulators=doc.scenes.map(s=>compileModulation(s.modulation));
 status("Reactive authoring enabled; original v1 field values are retained.");
}

function install(candidate){
 const checked=validateDocument(clone(candidate)),nextRenderer=compileReactive(checked);
 const nextMods=checked.scenes.map(s=>compileModulation(modConfig(s)));
 doc=checked;render=nextRenderer;modulators=nextMods;current=0;layerIndex=0;t=0;demoStart=0;
 lastFrame=null;morph=null;histories=new Map();lastSignalSample=-1;edited=false;dirty=true;
 $("edited").textContent="Preset";$("edited").classList.remove("changed");
 $("scene-count").textContent=String(doc.scenes.length).padStart(2,"0");
 $("compositions").replaceChildren(...doc.scenes.map((s,i)=>{
  const button=element("button","composition"),number=element("span","number",String(i+1).padStart(2,"0")),name=element("span","",s.name),swatches=element("span","swatches");
  button.type="button";button.dataset.scene=String(i);button.setAttribute("aria-label","Composition "+(i+1)+": "+s.name);
  const anchors=doc.palettes[s.layers[0].palette];for(const color of anchors.filter((_,j)=>j%Math.max(1,Math.floor(anchors.length/5))===0).slice(0,5)){const swatch=element("i");swatch.style.background="#"+color;swatches.append(swatch)}
  button.append(number,name,swatches);button.onclick=()=>selectScene(i);return button;
 }));
 $("scene-select").replaceChildren(...doc.scenes.map((s,i)=>new Option(String(i+1).padStart(2,"0")+" · "+s.name,i)));
 updateSceneUI();refreshDocument();ready=true;
 status("Catalogue ready. Choose a composition or shape its fields.");
}
function selectScene(index){
 if(!doc)return;index=(index+doc.scenes.length)%doc.scenes.length;if(index===current)return;
 if(!paused)captureMorph();else morph=null;
 current=index;layerIndex=0;modulators[current].reset();histories=new Map();lastSignalSample=-1;dirty=true;updateSceneUI();
 status(currentScene().name+" · "+currentScene().layers.length+" layers");
}
function updateSceneUI(){
 const scene=currentScene();$("scene-number").textContent="COMPOSITION "+String(current+1).padStart(2,"0")+" / "+String(doc.scenes.length).padStart(2,"0");
 $("scene-title").textContent=scene.name;$("scene-description").textContent=scene.description||"Original v1 composition.";
 $("scene-select").value=String(current);
 for(const b of $("compositions").children){const active=Number(b.dataset.scene)===current;b.classList.toggle("active",active);b.setAttribute("aria-current",active?"true":"false")}
 $("layer-readout").textContent=scene.layers.length+" layers · "+scene.layers.map(l=>l.kind).join(" / ");
 renderLayerEditor();renderModulationEditor();
}
function togglePause(){
 paused=!paused;dirty=!paused;lastAnimation=null;pendingDt=0;
 $("pause").textContent=paused?"Play ":"Pause ";$("pause").append(element("kbd","", "Space"));
 $("play-state").textContent=paused?"PAUSED":"RUNNING";status(paused?"Motion paused. Field controls remain editable.":"Motion resumed.");
}
function resetEvolution(){
 if(!render)return;t=0;demoStart=0;render.reset();for(const m of modulators)m.reset();if(recordedDemo)recordedDemo.reset();
 lastFrame=null;morph=null;histories=new Map();lastSignalSample=-1;dirty=true;pendingDt=0;lastAnimation=null;
 status("Evolution restarted from its deterministic initial state.");
}
function selectInput(options,value,onchange){
 const select=element("select");for(const option of options){const [v,label]=Array.isArray(option)?option:[option,option];select.append(new Option(label,v))}
 select.value=String(value);select.onchange=()=>onchange(select.value,select);return select;
}
function selectionRow(label,options,value,onchange){
 const row=element("label","field-row");row.append(element("span","",label),selectInput(options,value,onchange));return row;
}
function numberRow(label,value,bounds,step,onchange,range=true){
 const row=element("label","field-row");row.append(element("span","",label));
 let accepted=value;
 let slider=null;const input=element("input");input.type="number";input.min=String(bounds[0]);input.max=String(bounds[1]);input.step=String(step);input.value=String(value);input.setAttribute("aria-label",label);
 if(range){slider=element("input");slider.type="range";slider.min=input.min;slider.max=input.max;slider.step=input.step;slider.value=input.value;slider.setAttribute("aria-label",label+" slider");row.append(slider);}
 const commit=v=>{
  try{if(!Number.isFinite(v))throw new Error("Enter a finite number");onchange(v);accepted=v;input.value=String(v);if(slider)slider.value=String(v);}
  catch(e){status(e.message,true);input.value=String(accepted);if(slider)slider.value=String(accepted);}
 };
 input.onchange=()=>commit(Number(input.value));if(slider)slider.oninput=()=>commit(Number(slider.value));row.append(input);return row;
}
const LABELS={f:"Frequency",rate:"Motion",angle:"Angle",phase:"Phase",warp:"Warp",sym:"Symmetry",weight:"Blend",cycle:"Colour drift",depth:"Internal depth",lfo:"Internal LFO",couple:"Coupling"};
const STEPS={f:.1,rate:.01,angle:.01,phase:.05,warp:.01,sym:1,weight:.01,cycle:.001,depth:.01,lfo:.01,couple:.01};
function editLayer(key,value){
 const scene=currentScene(),layers=clone(scene.layers);layers[layerIndex][key]=value;validateLayers(layers,doc.palettes);scene.layers=layers;if(doc.version===1)render=compileReactive(doc);markEdited();
}
function renderLayerEditor(){
 const scene=currentScene();layerIndex=clamp(layerIndex,0,scene.layers.length-1);
 $("layer").replaceChildren(...scene.layers.map((l,i)=>new Option("Layer "+(i+1)+" · "+l.kind,i)));$("layer").value=String(layerIndex);
 const layer=scene.layers[layerIndex],form=$("layer-form");form.replaceChildren();
 form.append(selectionRow("Field",KINDS,layer.kind,value=>{
  const old=layer.kind;try{if(!KINDS.slice(0,10).includes(value))ensureReactive();editLayer("kind",value);renderLayerEditor();$("layer-readout").textContent=currentScene().layers.length+" layers · "+currentScene().layers.map(l=>l.kind).join(" / ")}
  catch(e){status(e.message,true);renderLayerEditor();}
 }));
 form.append(selectionRow("Palette",Object.keys(doc.palettes),layer.palette,value=>{editLayer("palette",value);renderLayerEditor();}));
 form.append(selectionRow("Blend mode",["mix","add","multiply","mask"],layer.op,value=>editLayer("op",value)));
 for(const key of ["weight","f","rate","warp","angle"])form.append(numberRow(LABELS[key],layer[key],BOUNDS[key],STEPS[key],v=>editLayer(key,v)));
 const advanced=element("details");advanced.append(element("summary","","Phase, coupling & internal LFO"));
 for(const key of ["phase","sym","cycle","couple","depth","lfo"])advanced.append(numberRow(LABELS[key],layer[key],BOUNDS[key],STEPS[key],v=>editLayer(key,v),false));
 form.append(advanced);
 if(STATEFUL.has(layer.kind)){
  const dynamics=element("details");dynamics.open=true;dynamics.append(element("summary","","Temporal system"));
  for(const [key,bounds] of Object.entries(DYNAMICS_BOUNDS)){
   const value=layer.dynamics?.[key]??DYNAMICS_DEFAULTS[key],step=["feed","kill","memory","diffusion"].includes(key) ? .001 : .01;
   dynamics.append(numberRow(key[0].toUpperCase()+key.slice(1),value,bounds,step,v=>{
    const layers=clone(currentScene().layers),l=layers[layerIndex];l.dynamics={...(l.dynamics||{}),[key]:v};validateLayers(layers,doc.palettes);currentScene().layers=layers;markEdited();
   },false));
  }
  form.append(dynamics);
 }
 $("palette-anchors").value=doc.palettes[layer.palette].join(" ");
 $("duplicate-layer").disabled=scene.layers.length>=4;$("remove-layer").disabled=scene.layers.length<=1;
}
function updateModulation(candidate,message="Modulation updated"){
 ensureReactive();validateSceneModulation(candidate,currentScene().layers);
 const compiled=compileModulation(candidate);currentScene().modulation=candidate;modulators[current]=compiled;markEdited(message);
}
function sourceUpdate(index,key,value){
 const candidate=clone(modConfig());candidate.signals[index][key]=value;updateModulation(candidate);
}
function renderSource(source,index){
 const card=element("details","source-card"),summary=element("summary"),name=element("span","source-id",source.id),kind=element("span","source-kind",source.type);
 const output=element("output","source-value","0.00");output.dataset.signal=source.id;summary.append(name,kind,output);card.append(summary);
 const numeric=(key,bounds,step=.01)=>card.append(numberRow(key[0].toUpperCase()+key.slice(1),source[key],bounds,step,v=>sourceUpdate(index,key,v),false));
 if(source.type==="lfo"){
  card.append(selectionRow("Wave",["sine","triangle","saw","pulse","smooth_noise"],source.wave,value=>sourceUpdate(index,"wave",value)));
  numeric("rate",[0,8],.005);numeric("phase",[0,1],.01);
 }else if(source.type==="envelope"){
  for(const key of ["period","attack","decay","gate","release"])numeric(key,key==="period"?[.05,600]:[0,600],.01);
  numeric("sustain",[0,1],.01);numeric("phase",[0,1],.01);
  card.append(element("p","fine-print","Attack + decay must fit the gate; gate + release must fit the period."));
 }else if(source.type==="recorded"){
  card.append(element("p","fine-print",source.points.length+" editable samples · "+source.duration+" seconds · "+(source.loop?"looping":"holds final value")+". Full curve points are available in Document."));
  card.append(selectionRow("Curve",["linear","smooth"],source.interpolation,value=>sourceUpdate(index,"interpolation",value)));
 }else if(source.type==="external"){
  const row=element("label","full-label","Channel"),input=element("input");input.type="text";input.value=source.channel;input.maxLength=48;input.style.width="100%";input.style.background="#19232d";input.style.color="inherit";input.style.border="1px solid #354250";input.style.padding="5px";
  input.onchange=()=>{try{sourceUpdate(index,"channel",input.value)}catch(e){status(e.message,true);input.value=source.channel}};row.append(input);card.append(row);numeric("fallback",[-1,1],.01);
 }else if(source.type==="parameter"){
  card.append(element("p","fine-print","Reads base layer "+(source.layer+1)+" · "+source.parameter+". Edit advanced relationships in Document."));
 }else{
  card.append(element("p","fine-print",source.operation+" of "+source.a+" and "+source.b+". Edit advanced relationships in Document."));
 }
 const remove=element("button","quiet","Remove source");remove.onclick=()=>{
  try{const config=clone(modConfig());if(config.routes.some(r=>r.source===source.id)||config.signals.some(s=>s.type==="combine"&&(s.a===source.id||s.b===source.id)))throw new Error("Remove this source’s routes and dependent combinations first.");
   config.signals.splice(index,1);updateModulation(config,"Source removed");renderModulationEditor();
  }catch(e){status(e.message,true)}
 };card.append(remove);return card;
}
function routeUpdate(index,key,value){
 const config=clone(modConfig());config.routes[index][key]=value;updateModulation(config);
}
function renderRoute(route,index){
 const card=element("div","route-card"),heading=element("div","route-heading"),remove=element("button","quiet","×");
 remove.setAttribute("aria-label","Remove route "+(index+1));remove.onclick=()=>{const config=clone(modConfig());config.routes.splice(index,1);updateModulation(config,"Route removed");renderModulationEditor()};
 heading.append(element("span","","ROUTE "+String(index+1).padStart(2,"0")),remove);card.append(heading);
 card.append(selectionRow("Source",modConfig().signals.map(s=>s.id),route.source,value=>routeUpdate(index,"source",value)));
 card.append(selectionRow("Layer",currentScene().layers.map((l,i)=>[i,"Layer "+(i+1)+" · "+l.kind]),route.layer,value=>routeUpdate(index,"layer",Number(value))));
 card.append(selectionRow("Target",Object.keys(PARAMETER_BOUNDS).map(k=>[k,LABELS[k]||k]),route.parameter,value=>routeUpdate(index,"parameter",value)));
 const grid=element("div","small-grid");
 for(const [key,label,lo,hi] of [["amount","Amount",-80,80],["offset","Offset",-80,80],["smoothing","Follow / s",0,10]]){
  const field=element("label","",label),input=element("input");input.type="number";input.min=String(lo);input.max=String(hi);input.step=".01";input.value=String(route[key]);input.setAttribute("aria-label","Route "+(index+1)+" "+label);
  input.onchange=()=>{try{routeUpdate(index,key,Number(input.value))}catch(e){status(e.message,true);input.value=String(route[key])}};field.append(input);grid.append(field);
 }
 card.append(grid);return card;
}
function renderModulationEditor(){
 const config=modConfig();$("source-count").textContent=String(config.signals.length);
 $("sources").replaceChildren(...config.signals.map(renderSource));if(!config.signals.length)$("sources").append(element("p","empty-state","Add a signal to make parameters evolve together."));
 $("routes").replaceChildren(...config.routes.map(renderRoute));if(!config.routes.length)$("routes").append(element("p","empty-state","Route a source to a layer parameter. Base values remain editable."));
 $("add-route").disabled=!config.signals.length||config.routes.length>=32;$("add-source").disabled=config.signals.length>=16;
 $("signal-summary").textContent=config.signals.length+" sources · "+config.routes.length+" routes";
}

function activeChannels(){
 if(demoMode==="synthetic"){
  const dt=Math.max(0,t-demoStart);
  return {energy:clamp(Math.sin(TAU*dt/7)*.55+Math.sin(TAU*dt/2.3)*.25,-1,1),kick:2*Math.exp(-10*((dt*1.5)%1))-1,tilt:Math.sin(TAU*dt/13)*.85};
 }
 if(demoMode==="recorded"&&recordedDemo)return recordedDemo(Math.max(0,t-demoStart),[{}]).signals;
 return external.connected&&!external.stale?external.channels:{};
}
async function chooseDemo(value,options={}){
 const request=++demoRequest;
 try{
  if(value!=="off")disconnectControl();
  if(value==="recorded"){
   status("Loading the labelled synthetic recording…");
   const response=await fetch("../examples/recorded-modulation-v1.json",{cache:"no-store"});if(!response.ok)throw new Error("Recording unavailable: "+response.status);
   const text=await response.text();if(text.length>1_000_000)throw new Error("Recording is too large");
   const candidate=compileModulation(JSON.parse(text));if(request!==demoRequest)return;recordedDemo=candidate;
  }
  if(request!==demoRequest)return;demoMode=value;demoStart=t;
  if(value!=="off"&&options?.selectTarget!==false){const index=doc.scenes.findIndex(s=>s.name==="Spectral Relay");if(index>=0)selectScene(index);}
  dirty=true;$("input-demo").value=value;
  status(value==="synthetic"?"Explicit synthetic energy, 90 BPM kick and tilt signals drive "+currentScene().name+".":value==="recorded"?"Playing a 12-second recorded synthetic signal fixture; the final value is held. Reset restarts it.":"Demo signals off. External routes use their declared fallbacks.");
 }catch(e){if(request===demoRequest){demoMode="off";$("input-demo").value="off";status(e.message,true);}}
}
function disconnectControl(){
 controlGeneration++;
 if(pollTimer)clearTimeout(pollTimer);if(pollAbort)pollAbort.abort();pollTimer=null;pollAbort=null;
 external={connected:false,token:"",channels:{},stale:true,age_ms:null,sequence:null,failures:0};
 $("control-token").value="";$("control-connect").textContent="Connect local input";$("control-status").textContent="No connection";$("external-badge").textContent="Off";
}
async function pollControl(generation=controlGeneration){
 if(!external.connected||generation!==controlGeneration)return;
 if(document.hidden){pollTimer=setTimeout(()=>pollControl(generation),1000);return;}
 const controller=new AbortController();pollAbort=controller;const timeout=setTimeout(()=>controller.abort(),1500);
 try{
  const response=await fetch("/v1/signals",{headers:{Authorization:"Bearer "+external.token},cache:"no-store",signal:controller.signal,credentials:"omit"});
  if(!response.ok)throw new Error("Local control returned "+response.status);
  const text=await response.text();if(text.length>16384)throw new Error("Control response is too large");
  const payload=JSON.parse(text);if(payload.version!==1||typeof payload.stale!=="boolean")throw new Error("Unsupported control response");
  const channels=validateChannels(payload.channels);if(!external.connected||generation!==controlGeneration)return;
  if(payload.control_enabled===false){disconnectControl();$("control-status").textContent="The evaluator receiver is disabled. Enable control explicitly in its launcher.";status("Local receiver is disabled.");return;}
  external.channels=payload.stale?{}:channels;external.stale=payload.stale;external.age_ms=payload.age_ms;external.sequence=payload.sequence;external.failures=0;
  $("external-badge").textContent=payload.stale?"Stale":"Live";
  $("control-status").textContent=payload.stale?"No recent signal; declared fallbacks are active.":"Sequence "+payload.sequence+" · "+Object.keys(channels).length+" channels · "+Math.round(payload.age_ms||0)+" ms old";
  if(!paused)dirty=true;
 }catch(e){
  if(!external.connected||generation!==controlGeneration)return;external.channels={};external.stale=true;external.failures++;
  $("external-badge").textContent="Stale";$("control-status").textContent=e.message;
  if(external.failures>=3){disconnectControl();$("control-status").textContent="Disconnected after three failed polls. "+e.message;status("Local input disconnected; fallback values remain active.",true);return;}
 }finally{clearTimeout(timeout);if(pollAbort===controller)pollAbort=null;}
 if(external.connected&&generation===controlGeneration)pollTimer=setTimeout(()=>pollControl(generation),100);
}
function connectControl(){
 if(external.connected){disconnectControl();status("Local input disconnected.");return;}
 const token=$("control-token").value.trim();if(!token){status("Paste the token printed by the local control server.",true);return;}
 if(!["127.0.0.1","localhost","[::1]"].includes(location.hostname)){status("Live input is available only from a loopback evaluator address.",true);return;}
 demoMode="off";demoRequest++;controlGeneration++;$("input-demo").value="off";
 external={connected:true,token,channels:{},stale:true,age_ms:null,sequence:null,failures:0};$("control-token").value="";$("control-connect").textContent="Disconnect local input";$("external-badge").textContent="Connecting";
 status("Local input enabled explicitly. Waiting for validated channels.");pollControl();
}


async function applyBootstrap(){
 const parameters=new URL(location.href).searchParams;
 for(const key of ["scene","demo"])if(parameters.getAll(key).length>1)throw new Error("Repeated startup option: "+key);
 const sceneText=parameters.get("scene"),demoText=parameters.get("demo")??"none";
 if(sceneText!==null&&(!/^(0|[1-9][0-9]{0,2})$/.test(sceneText)||Number(sceneText)>=doc.scenes.length))throw new Error("Startup scene must be an index from 0 to "+(doc.scenes.length-1));
 if(!["none","synthetic","recorded"].includes(demoText))throw new Error("Startup demo must be none, synthetic or recorded");
 if(sceneText!==null)selectScene(Number(sceneText));
 if(demoText!=="none"){
  await chooseDemo(demoText,{selectTarget:sceneText===null});
  if(demoMode!==demoText)throw new Error("The requested "+demoText+" demonstration could not be loaded");
 }
}

function paint(rgb){
 if(cells.width!==cols||cells.height!==rows){cells.width=cols;cells.height=rows;}
 if(cv.width!==cols*4||cv.height!==rows*8){cv.width=cols*4;cv.height=rows*8;}
 const img=cellctx.createImageData(cols,rows);
 for(let i=0,j=0;i<rgb.length;i+=3,j+=4){img.data[j]=rgb[i];img.data[j+1]=rgb[i+1];img.data[j+2]=rgb[i+2];img.data[j+3]=255;}
 cellctx.putImageData(img,0,0);ctx.imageSmoothingEnabled=false;ctx.drawImage(cells,0,0,cv.width,cv.height);
}
function sampleSignals(now,signals){
 if(now-lastSignalSample<50)return;lastSignalSample=now;
 const ids=Object.keys(signals).slice(0,8);
 for(const id of [...histories.keys()])if(!ids.includes(id))histories.delete(id);
 for(const id of ids){if(!histories.has(id))histories.set(id,[]);const values=histories.get(id);values.push(signals[id]);if(values.length>180)values.shift();}
}
function updateMonitor(){
 const width=scope.width,height=scope.height;scopectx.clearRect(0,0,width,height);scopectx.strokeStyle="#283943";scopectx.lineWidth=1;
 for(const y of [height*.15,height*.5,height*.85]){scopectx.beginPath();scopectx.moveTo(0,y);scopectx.lineTo(width,y);scopectx.stroke();}
 $("signal-values").replaceChildren();let colorIndex=0;
 for(const [id,values] of histories){
  const color=SIGNAL_COLORS[colorIndex++%SIGNAL_COLORS.length];scopectx.strokeStyle=color;scopectx.lineWidth=1.5;scopectx.beginPath();
  values.forEach((v,i)=>{const x=(180-values.length+i)*width/179,y=height*.5-clamp(v,-1,1)*height*.35;if(i)scopectx.lineTo(x,y);else scopectx.moveTo(x,y)});scopectx.stroke();
  const tag=element("span","signal-value"),dot=element("i"),output=element("output","",Number(values.at(-1)||0).toFixed(2));dot.style.background=color;tag.append(dot,element("span","",id),output);$("signal-values").append(tag);
 }
 if(!histories.size)$("signal-values").append(element("span","","No routed signals · field clocks remain autonomous"));
 for(const output of document.querySelectorAll("[data-signal]"))output.textContent=Number(lastDiagnostics.signals?.[output.dataset.signal]||0).toFixed(2);
}
function chooseResolution(){
 [wantedCols,wantedRows]=$("resolution").value.split(",").map(Number);cols=wantedCols;rows=wantedRows;overBudget=underBudget=0;dirty=true;
}
function updateReadouts(now){
 if(now-lastStats<250)return;lastStats=now;
 if(now-submissionStart>=1000){submittedFps=submitted*1000/(now-submissionStart);submitted=0;submissionStart=now;}
 $("cell-readout").textContent=cols+" × "+rows+" cells"+(cols!==wantedCols?" · adapted":"");
 $("time-readout").textContent=clockText(t);$("performance-summary").textContent=renderAverage.toFixed(1)+" ms render · "+submittedFps.toFixed(0)+" submissions/s";
 $("play-state").textContent=paused?"PAUSED":"RUNNING";updateMonitor();
}
function adaptResolution(){
 if(!$("adaptive").checked)return;
 const budget=Number($("budget").value);
 overBudget=renderAverage>budget?overBudget+1:0;underBudget=renderAverage<budget*.5?underBudget+1:0;
 if(overBudget>=12&&cols>60){cols=Math.max(60,Math.floor(cols*.9));rows=Math.max(16,Math.round(cols*wantedRows/wantedCols));overBudget=0;dirty=true;}
 else if(underBudget>=90&&cols<wantedCols){cols=Math.min(wantedCols,cols+8);rows=Math.round(cols*wantedRows/wantedCols);underBudget=0;dirty=true;}
}
function tick(now){
 requestAnimationFrame(tick);
 if(document.hidden){lastAnimation=null;pendingDt=0;return;}
 const dt=lastAnimation===null?0:Math.min(.1,(now-lastAnimation)/1000);lastAnimation=now;
 if(!paused)pendingDt+=dt;
 if(!render)return;
 const interval=1000/Number($("fps").value);
 if(lastSubmit!==null&&now-lastSubmit<interval-1){updateReadouts(now);return;}
 if(paused&&!dirty){updateReadouts(now);return;}
 lastSubmit=now;const frameDt=pendingDt;pendingDt=0;if(!paused)t=Math.min(1e7,t+frameDt*speed);
 const start=performance.now();
 try{
  const scene=currentScene(),evaluated=modulators[current](t,scene.layers,activeChannels());lastDiagnostics=evaluated;
  let rgb=render(current,cols,rows,t,depth,doc.version===1?null:evaluated.layers);
  if(morph){
   morph.elapsed+=Math.min(.1,frameDt);const fraction=Math.min(1,morph.elapsed/.8);
   const prior=morph.cols===cols&&morph.rows===rows?morph.rgb:resampleCells(morph.rgb,morph.cols,morph.rows,cols,rows);
   rgb=blendFrames(prior,rgb,fraction);if(fraction>=1)morph=null;
  }
  lastFrame=rgb.slice();lastCols=cols;lastRows=rows;
  paint(quantizeFrame(rgb,$("colour").value,Number($("levels").value)));
  renderMs=performance.now()-start;renderAverage=renderAverage?renderAverage*.9+renderMs*.1:renderMs;submitted++;dirty=false;
  sampleSignals(now,evaluated.signals);adaptResolution();updateReadouts(now);
 }catch(e){
  errorCount++;paused=true;dirty=false;$("pause").textContent="Play";status("Rendering paused: "+e.message,true);
 }
}

$("scene-select").onchange=()=>selectScene(Number($("scene-select").value));
$("previous").onclick=()=>selectScene(current-1);$("next").onclick=()=>selectScene(current+1);
$("pause").onclick=togglePause;$("reset").onclick=resetEvolution;
$("speed").oninput=()=>{speed=Number($("speed").value);$("speed-value").textContent=speed.toFixed(2)+"×";dirty=true;};
$("depth").oninput=()=>{depth=Number($("depth").value);$("depth-value").textContent=depth.toFixed(2);dirty=true;};
$("resolution").onchange=chooseResolution;for(const id of ["fps","colour","levels","budget"])$(id).onchange=()=>{dirty=true;};
$("adaptive").onchange=()=>{if(!$("adaptive").checked)chooseResolution();};
$("layer").onchange=()=>{layerIndex=Number($("layer").value);renderLayerEditor();};
$("duplicate-layer").onclick=()=>{
 try{const layers=clone(currentScene().layers);if(layers.length>=4)return;layers.push(clone(layers[layerIndex]));layers.at(-1).weight=.25;validateLayers(layers,doc.palettes);currentScene().layers=layers;if(doc.version===1)render=compileReactive(doc);layerIndex=layers.length-1;markEdited("Layer duplicated at quarter strength.");updateSceneUI();}
 catch(e){status(e.message,true);}
};
$("remove-layer").onclick=()=>{
 try{
  const scene=currentScene();if(scene.layers.length<=1)return;const config=clone(modConfig());
  if(config.routes.some(r=>r.layer===layerIndex)||config.signals.some(s=>s.type==="parameter"&&s.layer===layerIndex))throw new Error("Remove routes and parameter sources for this layer first.");
  const layers=clone(scene.layers);layers.splice(layerIndex,1);for(const r of config.routes)if(r.layer>layerIndex)r.layer--;for(const s of config.signals)if(s.type==="parameter"&&s.layer>layerIndex)s.layer--;
  validateLayers(layers,doc.palettes);validateSceneModulation(config,layers);scene.layers=layers;if(doc.version===2){scene.modulation=config;modulators[current]=compileModulation(config);}else render=compileReactive(doc);
  layerIndex=Math.min(layerIndex,layers.length-1);markEdited("Layer removed.");updateSceneUI();
 }catch(e){status(e.message,true);}
};
$("apply-palette").onclick=()=>{
 try{
  const palette=currentScene().layers[layerIndex].palette,anchors=$("palette-anchors").value.trim().split(/[\s,]+/).map(c=>c.replace(/^#/,""));
  const candidate=clone(doc);candidate.palettes[palette]=anchors;validateDocument(candidate);const next=compileReactive(candidate);captureMorph();doc=candidate;render=next;markEdited("Palette applied; "+anchors.length+" original RGB anchors retained.");
 }catch(e){status(e.message,true);}
};
$("add-source").onclick=()=>{
 try{
  ensureReactive();const config=clone(modConfig()),type=$("new-source-type").value;let number=1;while(config.signals.some(s=>s.id==="signal"+number))number++;
  const id="signal"+number;let source;
  if(type==="lfo")source={id,type,wave:"sine",rate:.1,phase:0};
  else if(type==="envelope")source={id,type,period:4,attack:.5,decay:.5,sustain:.4,gate:2.5,release:1,phase:0};
  else if(type==="external")source={id,type,channel:"energy",fallback:0};
  else source={id,type:"recorded",duration:8,loop:true,interpolation:"smooth",points:[[0,0],[2,.8],[4,-.4],[6,.5],[8,0]]};
  config.signals.push(source);updateModulation(config,"Signal source added.");renderModulationEditor();
 }catch(e){status(e.message,true);}
};
$("add-route").onclick=()=>{
 try{const config=clone(modConfig());if(!config.signals.length)return;config.routes.push({source:config.signals[0].id,layer:layerIndex,parameter:"warp",amount:.2,offset:0,smoothing:.2});updateModulation(config,"Route added.");renderModulationEditor();}
 catch(e){status(e.message,true);}
};
for(const tab of document.querySelectorAll("[data-panel]"))tab.onclick=()=>{
 for(const button of document.querySelectorAll("[data-panel]")){const active=button===tab;button.classList.toggle("active",active);button.setAttribute("aria-pressed",String(active));$("panel-"+button.dataset.panel).hidden=!active;}
 if(tab.dataset.panel==="document")refreshDocument();
};
$("export").onclick=exportDocument;$("refresh-document").onclick=refreshDocument;
$("apply-document").onclick=()=>{try{const text=$("document-editor").value;if(new TextEncoder().encode(text).length>1_000_000)throw new Error("Document exceeds 1 MB");install(JSON.parse(text));}catch(e){status(e.message,true);}};
$("import").onchange=async()=>{try{const file=$("import").files[0];if(!file)return;if(file.size>1_000_000)throw new Error("Document exceeds 1 MB");install(JSON.parse(await file.text()));status("Imported "+file.name);}catch(e){status(e.message,true);}finally{$("import").value="";}};
$("control-connect").onclick=connectControl;
$("help").onclick=()=>$("help-dialog").showModal();$("close-help").onclick=()=>$("help-dialog").close();
$("fullscreen").onclick=()=>{const action=document.fullscreenElement?document.exitFullscreen():$("stage").requestFullscreen();action?.catch(e=>status(e.message,true));};
$("capture").onclick=()=>cv.toBlob(blob=>{if(blob)download(blob,"plasmaterm-"+currentScene().name.toLowerCase().replace(/[^a-z0-9]+/g,"-")+".png");},"image/png");
function finishRecording(){if(mediaRecorder&&mediaRecorder.state!=="inactive")mediaRecorder.stop();}
$("record").onclick=()=>{
 if(mediaRecorder){finishRecording();return;}
 if(typeof MediaRecorder==="undefined"||!cv.captureStream){status("This browser does not support canvas video recording; save PNG or use the offline evaluator.",true);return;}
 try{
  const stream=cv.captureStream(Math.min(30,Number($("fps").value))),chunks=[];let size=0;
  const options=MediaRecorder.isTypeSupported("video/webm;codecs=vp9")?{mimeType:"video/webm;codecs=vp9",videoBitsPerSecond:3_000_000}:{};
  const recorder=new MediaRecorder(stream,options);mediaRecorder=recorder;
  recorder.ondataavailable=e=>{if(e.data.size){chunks.push(e.data);size+=e.data.size;if(size>16_000_000)finishRecording();}};
  recorder.onerror=()=>{status("Video recording failed.",true);finishRecording();};
  recorder.onstop=()=>{clearTimeout(recordTimer);for(const track of stream.getTracks())track.stop();if(chunks.length)download(new Blob(chunks,{type:recorder.mimeType||"video/webm"}),"plasmaterm-motion.webm");mediaRecorder=null;$("record").textContent="Record 8 s";$("capture-status").textContent="Recording saved";};
  recorder.start(250);$("record").textContent="Stop recording";$("capture-status").textContent="Capturing this canvas · maximum 8 seconds";recordTimer=setTimeout(finishRecording,8000);
 }catch(e){mediaRecorder=null;status(e.message,true);}
};
if(typeof MediaRecorder==="undefined"||!cv.captureStream){$("record").disabled=true;$("record").title="Canvas recording is unavailable in this browser";}
document.addEventListener("visibilitychange",()=>{lastAnimation=null;pendingDt=0;if(document.hidden)finishRecording();else dirty=true;});
window.addEventListener("pagehide",()=>{disconnectControl();finishRecording();});
reduced.addEventListener("change",event=>{if(event.matches&&!paused)togglePause();});
document.addEventListener("keydown",event=>{
 if(event.ctrlKey||event.altKey||event.metaKey||event.repeat||event.target instanceof Element&&event.target.closest("input,textarea,select,[contenteditable=true]")||$("help-dialog").open)return;
 let handled=true;
 if(event.key===" ")togglePause();
 else if(event.key==="[")selectScene(current-1);
 else if(event.key==="]")selectScene(current+1);
 else if(/^[0-9]$/.test(event.key))selectScene(Number(event.key));
 else if(event.key==="r"||event.key==="R")resetEvolution();
 else if(event.key==="s"||event.key==="S")exportDocument();
 else if(event.key==="f"||event.key==="F")$("fullscreen").click();
 else if(event.key==="?")$("help-dialog").showModal();
 else if(event.key==="+"||event.key==="="||event.key==="-"){speed=clamp(speed+(event.key==="-"?-.1:.1),.05,4);$("speed").value=String(speed);$("speed").oninput();}
 else if(event.key===","||event.key==="."){depth=clamp(depth+(event.key===","?-.1:.1),0,2);$("depth").value=String(depth);$("depth").oninput();}
 else handled=false;
 if(handled)event.preventDefault();
});
const demoLabel=element("label","slider-label","Input");
const demoSelect=selectInput([["off","Off"],["synthetic","Synthetic demo"],["recorded","Recorded demo"]],"off",chooseDemo);demoSelect.id="input-demo";demoLabel.append(demoSelect);document.querySelector(".transport").append(demoLabel);
$("pause").textContent=paused?"Play ":"Pause ";$("pause").append(element("kbd","","Space"));
window.plasmaReactive=Object.freeze({
 snapshot:()=>({ready,scene:current,name:doc?.scenes[current]?.name,time:t,paused,cols,rows,edited,renderMs,renderAverage,submittedFps,errorCount,fieldStats:render?.stats||{},signals:{...(lastDiagnostics.signals||{})},external:{connected:external.connected,stale:external.stale,sequence:external.sequence},demoMode,documentVersion:doc?.version}),
 frameHash:()=>{if(!lastFrame)return null;let hash=2166136261;for(const value of lastFrame)hash=Math.imul(hash^value,16777619);return(hash>>>0).toString(16);},
});
try{
 const response=await fetch("../instrument-v2.json",{cache:"no-store"});if(!response.ok)throw new Error("Catalogue fetch failed: "+response.status);
 const text=await response.text();if(new TextEncoder().encode(text).length>1_000_000)throw new Error("Catalogue exceeds 1 MB");install(JSON.parse(text));await applyBootstrap();
}catch(e){paused=true;dirty=true;$("pause").textContent="Play";status("Open using the local evaluator launcher, or import a valid document. "+e.message,true);}
requestAnimationFrame(tick);
