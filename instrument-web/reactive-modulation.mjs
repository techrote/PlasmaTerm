/* Bounded PlasmaTerm modulation v1. GPL-3.0; parity with reactive_modulation.py. */
export const PARAMETER_BOUNDS = Object.freeze({
  f: [.1,40], rate: [-4,4], angle: [-7,7], phase: [-100,100],
  warp: [0,1], weight: [0,1], cycle: [-1,1], depth: [0,2],
  lfo: [0,4], couple: [-4,4]
});
export const EMPTY_MODULATION = {version:1, signals:[], routes:[]};
const WAVES = ["sine","triangle","saw","pulse","smooth_noise"];
const OPERATIONS = ["multiply","average","difference","min","max"];
const own = (o,k) => Object.prototype.hasOwnProperty.call(o,k);
const object = o => o !== null && typeof o === "object" && !Array.isArray(o);
const exact = (o,required,optional=[]) => object(o) && required.every(k=>own(o,k))
  && Object.keys(o).every(k=>required.includes(k)||optional.includes(k));
const identifier = value => typeof value === "string" && /^[a-z][a-z0-9_.-]{0,47}$/.test(value)
  && !["constructor","prototype"].includes(value);
const bounded = (value,lo,hi,label="number") => {
  if(typeof value !== "number" || !Number.isFinite(value) || value<lo || value>hi) throw Error("invalid "+label);
  return value;
};
const clone = value => JSON.parse(JSON.stringify(value));
const smooth = x => x*x*(3-2*x);
const clamp = (x,lo,hi) => Math.max(lo,Math.min(hi,x));

function target(layer,parameter){
  if(!Number.isInteger(layer)||layer<0||layer>=4||typeof parameter!=="string"||!own(PARAMETER_BOUNDS,parameter))
    throw Error("invalid modulation target");
}

export function validateChannels(channels){
  if(!object(channels)||Object.keys(channels).length>16) throw Error("invalid channel count");
  for(const [name,value] of Object.entries(channels)){
    if(!identifier(name)) throw Error("invalid channel name");
    bounded(value,-1,1,"channel value");
  }
  return channels;
}

export function validateModulation(config){
  if(!exact(config,["version","signals","routes"])||config.version!==1) throw Error("unsupported modulation document");
  const {signals,routes}=config;
  if(!Array.isArray(signals)||signals.length>16) throw Error("invalid signal count");
  if(!Array.isArray(routes)||routes.length>32) throw Error("invalid route count");
  const seen=new Set();
  for(const signal of signals){
    if(!object(signal)||!identifier(signal.id)||seen.has(signal.id)) throw Error("invalid or duplicate signal id");
    const kind=signal.type;
    if(kind==="lfo"){
      if(!exact(signal,["id","type","wave","rate","phase"],["seed"])||!WAVES.includes(signal.wave)) throw Error("invalid LFO");
      bounded(signal.rate,0,8,"LFO rate");bounded(signal.phase,0,1,"LFO phase");
      const seed=signal.seed??0;
      if(!Number.isInteger(seed)||seed<0||seed>0xFFFFFFFF||(own(signal,"seed")&&signal.seed===null)) throw Error("invalid LFO seed");
    }else if(kind==="envelope"){
      if(!exact(signal,["id","type","period","attack","decay","sustain","gate","release","phase"])) throw Error("invalid envelope");
      bounded(signal.period,.05,600,"envelope period");
      for(const key of ["attack","decay","gate","release"]) bounded(signal[key],0,600,"envelope "+key);
      bounded(signal.sustain,0,1,"envelope sustain");bounded(signal.phase,0,1,"envelope phase");
      if(signal.attack+signal.decay>signal.gate||signal.gate+signal.release>signal.period) throw Error("envelope segments exceed period or gate");
    }else if(kind==="recorded"){
      if(!exact(signal,["id","type","duration","loop","interpolation","points"])) throw Error("invalid recording");
      bounded(signal.duration,.001,3600,"recording duration");
      if(typeof signal.loop!=="boolean"||!["linear","smooth"].includes(signal.interpolation)) throw Error("invalid playback mode");
      const points=signal.points;
      if(!Array.isArray(points)||points.length<2||points.length>4096) throw Error("invalid recording point count");
      let last=-1;
      for(const point of points){
        if(!Array.isArray(point)||point.length!==2) throw Error("invalid recording point");
        bounded(point[0],0,signal.duration,"recording time");bounded(point[1],-1,1,"recording value");
        if(point[0]<=last) throw Error("recording times must increase");
        last=point[0];
      }
      if(points[0][0]!==0||points.at(-1)[0]!==signal.duration) throw Error("recording must include both endpoints");
      if(signal.loop&&points[0][1]!==points.at(-1)[1]) throw Error("loop endpoints must have the same value");
    }else if(kind==="external"){
      if(!exact(signal,["id","type","channel","fallback"])||!identifier(signal.channel)) throw Error("invalid external signal");
      bounded(signal.fallback,-1,1,"external fallback");
    }else if(kind==="parameter"){
      if(!exact(signal,["id","type","layer","parameter"])) throw Error("invalid parameter relationship");
      target(signal.layer,signal.parameter);
    }else if(kind==="combine"){
      if(!exact(signal,["id","type","operation","a","b"])||!OPERATIONS.includes(signal.operation)) throw Error("invalid combination");
      if(!identifier(signal.a)||!identifier(signal.b)||!seen.has(signal.a)||!seen.has(signal.b)) throw Error("combination must reference earlier signals");
    }else throw Error("unsupported signal type");
    seen.add(signal.id);
  }
  for(const route of routes){
    if(!exact(route,["source","layer","parameter","amount","offset","smoothing"])||!identifier(route.source)||!seen.has(route.source))
      throw Error("invalid route or missing source");
    target(route.layer,route.parameter);
    bounded(route.amount,-80,80,"route amount");bounded(route.offset,-80,80,"route offset");bounded(route.smoothing,0,10,"route smoothing");
  }
  return config;
}

function noise(index,seed){
  let x=(seed^Math.imul(index,0x9E3779B1))>>>0;
  x=(x^(x>>>16))>>>0;x=Math.imul(x,0x7FEB352D)>>>0;
  x=(x^(x>>>15))>>>0;x=Math.imul(x,0x846CA68B)>>>0;
  x=(x^(x>>>16))>>>0;
  return x/0xFFFFFFFF*2-1;
}

function lfo(signal,t){
  const phase=t*signal.rate+signal.phase,i=Math.floor(phase),x=phase-i;
  if(signal.wave==="sine")return Math.sin(2*Math.PI*x);
  if(signal.wave==="triangle")return 1-4*Math.abs(x-.5);
  if(signal.wave==="saw")return 2*x-1;
  if(signal.wave==="pulse")return x<.5?1:-1;
  const a=noise(i,signal.seed??0),b=noise(i+1,signal.seed??0);
  return a+(b-a)*smooth(x);
}

function envelope(signal,t){
  const x=(t+signal.phase*signal.period)%signal.period;
  const {attack,decay,gate,release,sustain}=signal;
  if(x<attack)return smooth(x/attack);
  if(x<attack+decay)return 1+(sustain-1)*smooth((x-attack)/decay);
  if(x<gate)return sustain;
  if(x<gate+release)return sustain*(1-smooth((x-gate)/release));
  return 0;
}

function checkLayers(config,layers){
  if(!Array.isArray(layers)||layers.length<1||layers.length>4||!layers.every(object)) throw Error("invalid layer list");
  for(const item of [...config.routes,...config.signals.filter(s=>s.type==="parameter")]){
    if(item.layer>=layers.length||!own(layers[item.layer],item.parameter)) throw Error("modulation references a missing layer or parameter");
    bounded(layers[item.layer][item.parameter],...PARAMETER_BOUNDS[item.parameter],"base parameter");
  }
}

export function validateSceneModulation(config,layers){
  validateModulation(config);checkLayers(config,layers);return config;
}

export function compileModulation(input=EMPTY_MODULATION){
  const config=clone(validateModulation(input)),times=new Map();
  for(const s of config.signals)if(s.type==="recorded")times.set(s.id,s.points.map(p=>p[0]));
  let lastTime=null,filtered=[];
  function evaluate(t,layers,external={}){
    bounded(t,0,1e7,"transport time");checkLayers(config,layers);validateChannels(external);
    const reset=lastTime===null||t<lastTime,dt=reset?0:t-lastTime,signals={};
    for(const s of config.signals){
      let value;
      if(s.type==="lfo")value=lfo(s,t);
      else if(s.type==="envelope")value=envelope(s,t);
      else if(s.type==="recorded"){
        const stamp=s.loop?t%s.duration:Math.min(t,s.duration),ts=times.get(s.id);
        let lo=0,hi=ts.length;
        while(lo<hi){const mid=(lo+hi)>>>1;if(stamp<ts[mid])hi=mid;else lo=mid+1;}
        const i=Math.min(ts.length-2,Math.max(0,lo-1)),a=s.points[i],b=s.points[i+1];
        let f=(stamp-a[0])/(b[0]-a[0]);if(s.interpolation==="smooth")f=smooth(f);
        value=a[1]+(b[1]-a[1])*f;
      }else if(s.type==="external")value=own(external,s.channel)?external[s.channel]:s.fallback;
      else if(s.type==="parameter"){
        const [lo,hi]=PARAMETER_BOUNDS[s.parameter];value=(layers[s.layer][s.parameter]-lo)/(hi-lo)*2-1;
      }else{
        const a=signals[s.a],b=signals[s.b],op=s.operation;
        value=op==="multiply"?a*b:op==="average"?(a+b)/2:op==="difference"?(a-b)/2:op==="min"?Math.min(a,b):Math.max(a,b);
      }
      signals[s.id]=clamp(value,-1,1);
    }
    const resolved=clone(layers),totals=new Map(),next=[];
    for(const [i,r]of config.routes.entries()){
      let value=signals[r.source];
      if(!reset&&r.smoothing>0){const alpha=-Math.expm1(-dt/r.smoothing);value=filtered[i]+(value-filtered[i])*alpha;}
      next.push(value);const key=r.layer+":"+r.parameter;
      totals.set(key,(totals.get(key)||0)+r.offset+r.amount*value);
    }
    const clamped=[];
    for(const [key,delta]of totals){
      const [i,p]=key.split(":"),layer=Number(i),[lo,hi]=PARAMETER_BOUNDS[p],raw=layers[layer][p]+delta,value=clamp(raw,lo,hi);
      resolved[layer][p]=value;if(value!==raw)clamped.push({layer,parameter:p});
    }
    lastTime=t;filtered=next;
    return {layers:resolved,signals,clamped,reset};
  }
  evaluate.reset=()=>{lastTime=null;filtered=[];};
  return evaluate;
}
