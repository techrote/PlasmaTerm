/* Bounded v2 field synthesis, paired with reactive_fields.py. GPL-3.0. */
import {compile as compileV1, table} from "./field.mjs";

const V1_KINDS = ["harmonic", "radial", "angular", "nested", "vortex", "anisotropic", "cellular", "fractal", "filament", "caustic"];
const KINDS = [...V1_KINDS, "interference", "recursive", "flow", "feedback", "reaction", "membrane"];
const STATEFUL = new Set(["flow", "feedback", "reaction", "membrane"]);
const BOUNDS = {f:[.1,40], rate:[-4,4], angle:[-7,7], phase:[-100,100], warp:[0,1], sym:[1,16], weight:[0,1], cycle:[-1,1], depth:[0,2], lfo:[0,4], couple:[-4,4]};
const DYNAMICS_BOUNDS = {memory:[0,.995], flow:[-2,2], diffusion:[0,.24], feed:[0,.08], kill:[0,.09], excitation:[0,1]};
const DYNAMICS_DEFAULTS = {memory:.92, flow:.35, diffusion:.16, feed:.036, kill:.061, excitation:.6};
const SIM_HZ=60, MAX_STEPS=8, SIM_MAX_COLS=128, SIM_MAX_ROWS=64, MAX_STATES=8, TAU=2*Math.PI;
const {sin,cos,hypot,atan2,exp,abs,floor,min,max,tanh}=Math;
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const object=o=>o!==null && typeof o==="object" && !Array.isArray(o);
const nameOK=s=>typeof s==="string"&&Array.from(s).length>=1&&Array.from(s).length<=64&&!/[\uD800-\uDFFF]/u.test(s);
const clamp=(v,a,b)=>max(a,min(b,v));
function bounded(v,a,b){if(typeof v!=="number"||!Number.isFinite(v)||v<a||v>b)throw new Error("invalid bounded number");return v;}

function validateLayers(layers,palettes){
  if(!Array.isArray(layers)||layers.length<1||layers.length>4)throw new Error("a scene needs one to four layers");
  const required=[...Object.keys(BOUNDS),"kind","palette","op"], allowed=[...required,"dynamics"];
  for(const l of layers){
    if(!object(l)||!required.every(k=>own(l,k))||Object.keys(l).some(k=>!allowed.includes(k)))throw new Error("invalid reactive layer schema");
    if(!KINDS.includes(l.kind)||!["mix","add","multiply","mask"].includes(l.op)||typeof l.palette!=="string"||!own(palettes,l.palette))throw new Error("invalid field, blend or palette");
    for(const [key,[lo,hi]] of Object.entries(BOUNDS))bounded(l[key],lo,hi);
    if(!Number.isInteger(l.sym))throw new Error("sym must be integral");
    const d=own(l,"dynamics")?l.dynamics:{};
    if(!object(d)||Object.keys(d).some(k=>!own(DYNAMICS_BOUNDS,k)))throw new Error("invalid dynamics schema");
    for(const [key,value] of Object.entries(d))bounded(value,...DYNAMICS_BOUNDS[key]);
  }
  return layers;
}

function validateFields(doc){
  if(!object(doc)||doc.version!==2)throw new Error("unsupported reactive field document");
  if(!object(doc.palettes)||Object.keys(doc.palettes).length<1||Object.keys(doc.palettes).length>64)throw new Error("invalid palette count");
  for(const [name,colors] of Object.entries(doc.palettes)){
    if(!nameOK(name)||!Array.isArray(colors)||colors.length<2||colors.length>256||!colors.every(c=>typeof c==="string"&&/^[0-9a-fA-F]{6}$/.test(c)))throw new Error("invalid palette");
  }
  if(!Array.isArray(doc.scenes)||doc.scenes.length<1||doc.scenes.length>64)throw new Error("invalid scene count");
  for(const scene of doc.scenes){
    if(!object(scene))throw new Error("invalid scene");
    if(own(scene,"name")&&!nameOK(scene.name))throw new Error("invalid scene name");
    const seed=own(scene,"seed")?scene.seed:0;
    if(!Number.isInteger(seed)||seed<0||seed>0xffffffff)throw new Error("seed must be a uint32");
    validateLayers(scene.layers,doc.palettes);
  }
  return doc;
}

class Clock {
  constructor(t,l){
    this.start=this.end=t;
    this.rates0=this.rates1=[l.rate,l.cycle,l.lfo];
    this.phase0=this.phase1=this.rates1.map(rate=>t*rate);
    this.kind=l.kind;
  }
  advance(t,l){
    this.start=this.end;this.end=t;
    this.phase0=this.phase1;this.rates0=this.rates1;
    this.rates1=[l.rate,l.cycle,l.lfo];
    const dt=this.end-this.start;
    this.phase1=this.phase0.map((p,i)=>p+dt*.5*(this.rates0[i]+this.rates1[i]));
    this.kind=l.kind;
  }
  sample(t){
    const span=this.end-this.start;
    if(span<=0)return this.phase1;
    const dt=min(span,max(0,t-this.start));
    return this.phase0.map((p,i)=>p+dt*this.rates0[i]+.5*dt*dt*(this.rates1[i]-this.rates0[i])/span);
  }
}
function phase(l,t,mod,clock){const p=clock.sample(t);return p[0]+l.phase+mod*l.depth*sin(TAU*p[2]);}

function analytic(kind,x,y,p,f,sym){
  const r=hypot(x,y),a=atan2(y,x);
  switch(kind){
    case "harmonic":return (sin(f*x+p)+sin(f*y-p*.8)+sin(f*(x+y)*.7+p*.4))/3;
    case "radial":return sin(f*r-p+.8*cos(3*a));
    case "angular":return cos(sym*a+p)*sin(f*r-p*.35);
    case "nested":return sin(f*x+p+2*sin(f*y*.7-p))*cos(f*y*.55+p*.4);
    case "vortex":return sin(f*r+sym*a+p+2*cos(f*r*.3-p));
    case "anisotropic":return sin(f*x+p)*cos(f*y*.27-p*.4);
    case "cellular":return 1-2*abs(sin(f*x+p)*sin(f*y-p*.6));
    case "fractal":return (sin(f*(x+y)+p)+.5*sin(2*f*(x-y)-p)+.25*sin(4*f*r+p*.5))/1.75;
    case "filament":return 2*exp(-12*sin(f*x+p+2*cos(f*y-p))**2)-1;
    case "caustic":return cos(f*r+p+3*sin(f*x*.6-p))*cos(f*y-p*.8);
    case "interference":{
      const r1=hypot(x-.43*cos(p*.21),y-.34*sin(p*.17));
      const r2=hypot(x+.46*cos(p*.19),y+.31*sin(p*.23));
      const r3=hypot(x-.35*sin(p*.13),y+.41*cos(p*.11));
      return (sin(f*r1-p)+sin(f*r2+p*.73)+sin(f*r3-p*.43))/3;
    }
    case "recursive":{
      let u=x,v=y,out=0;
      for(let octave=0;octave<4;octave++){
        out+=(.5**octave)*sin(f*.55*u+p*(.3+.1*octave))*cos(f*.55*v-p*.23);
        const nu=1.7*u+.32*sin(2.4*v+p*.2),nv=1.7*v+.32*sin(2.4*u-p*.17);u=nu;v=nv;
      }
      return out/1.875;
    }
    default:throw new Error("stateful field requires a reactive engine");
  }
}

function grid(cols,rows){
  if(!Number.isInteger(cols)||!Number.isInteger(rows)||cols<1||cols>400||rows<1||rows>200)throw new Error("viewport out of bounds");
  const scale=max(cols,2*rows)/2,x=new Float64Array(cols*rows),y=new Float64Array(cols*rows);
  for(let j=0;j<rows;j++)for(let i=0;i<cols;i++){const k=j*cols+i;x[k]=(i+.5-cols/2)/scale;y[k]=(j+.5-rows/2)*2/scale;}
  return {x,y};
}
function hash(seed){
  let v=(seed^0x9e3779b9)>>>0;
  v=Math.imul(v^(v>>>16),0x21f0aaad)>>>0;
  v=Math.imul(v^(v>>>15),0x735a2d97)>>>0;
  return ((v^(v>>>15))>>>0)/4294967296;
}
function lap(a,i,j,w,h){return a[((j+h-1)%h)*w+i]+a[((j+1)%h)*w+i]+a[j*w+(i+w-1)%w]+a[j*w+(i+1)%w]-4*a[j*w+i];}
function sample(a,x,y,w,h,wrap=true){
  if(wrap){x=((x%w)+w)%w;y=((y%h)+h)%h;}else{x=clamp(x,0,w-1);y=clamp(y,0,h-1);}
  const ix=floor(x),iy=floor(y),fx=x-ix,fy=y-iy;
  const nx=wrap?(ix+1)%w:min(ix+1,w-1),ny=wrap?(iy+1)%h:min(iy+1,h-1);
  return (a[iy*w+ix]*(1-fx)+a[iy*w+nx]*fx)*(1-fy)+(a[ny*w+ix]*(1-fx)+a[ny*w+nx]*fx)*fy;
}

class State {
  constructor(kind,cols,rows,seed,t,l,mod,clock){
    const scale=min(1,SIM_MAX_COLS/cols,SIM_MAX_ROWS/rows);
    this.cols=max(1,floor(cols*scale));this.rows=max(1,floor(rows*scale));
    const g=grid(this.cols,this.rows);this.x=g.x;this.y=g.y;
    const n=this.cols*this.rows;
    this.a=new Float64Array(n);this.b=new Float64Array(n);
    this.nextA=new Float64Array(n);this.nextB=new Float64Array(n);this.work=new Float64Array(n);
    this.tick=floor(t*SIM_HZ+1e-8);this.lastTime=t;this.kind=kind;this.seed=seed;
    const p=phase(l,t,mod,clock)+hash(seed)*TAU;
    for(let k=0;k<n;k++){
      const x=this.x[k],y=this.y[k],q=.5+.5*sin(l.f*x+1.7*sin(l.f*.6*y-p)+p);
      this.a[k]=q;
      if(kind==="reaction"){
        let patch=0;
        for(let m=0;m<12;m++){
          const cx=(hash((seed+m*3+1)>>>0)*2-1)*.82,cy=(hash((seed+m*3+2)>>>0)*2-1)*.58;
          const radius=.065+.07*hash((seed+m*3+3)>>>0);
          patch=max(patch,clamp((radius-hypot(x-cx,y-cy))/.025,0,1));
        }
        this.a[k]=1-.5*patch;this.b[k]=.45*patch;
      }else if(kind==="membrane")this.a[k]=(q-.5)*.04;
    }
    this.previous=new Float64Array(this.field());
  }
  step(l,t,mod,clock){
    this.previous.set(this.field());
    const d={...DYNAMICS_DEFAULTS,...l.dynamics},p=phase(l,t,mod,clock)+hash(this.seed)*TAU;
    const w=this.cols,h=this.rows,c=cos(l.angle),s=sin(l.angle),f=l.f,a=this.a,b=this.b;
    const na=this.nextA,nb=this.nextB;
    if(this.kind==="reaction"){
      for(let j=0;j<h;j++)for(let i=0;i<w;i++){
        const k=j*w+i,x=this.x[k],y=this.y[k],u=x*c-y*s,v=x*s+y*c,ab2=a[k]*b[k]*b[k];
        const stimulus=d.excitation*.002*max(0,sin(f*u+p)*sin(f*v-p*.7)-.85);
        na[k]=clamp(a[k]+d.diffusion*lap(a,i,j,w,h)-ab2+d.feed*(1-a[k])-stimulus,0,1);
        nb[k]=clamp(b[k]+d.diffusion*.5*lap(b,i,j,w,h)+ab2-(d.feed+d.kill)*b[k]+stimulus,0,1);
      }
      this.a=na;this.nextA=a;this.b=nb;this.nextB=b;
    }else if(this.kind==="membrane"){
      const ox1=.42*cos(p*.19),oy1=.3*sin(p*.23),ox2=.38*sin(p*.17),oy2=.27*cos(p*.13);
      for(let j=0;j<h;j++)for(let i=0;i<w;i++){
        const k=j*w+i,x=this.x[k],y=this.y[k],u=x*c-y*s,v=x*s+y*c;
        const source1=exp(-45*((u-ox1)**2+(v-oy1)**2)),source2=exp(-38*((u+ox2)**2+(v+oy2)**2));
        const drive=(source1*sin(p*2.3)-source2*sin(p*1.7))*.018*d.excitation;
        // Restore the uniform displacement mode, which velocity damping alone leaves free.
        nb[k]=clamp(d.memory*b[k]+d.diffusion*lap(a,i,j,w,h)-.002*a[k]+drive,-.5,.5);
        na[k]=clamp(a[k]+nb[k],-1,1);
      }
      this.a=na;this.nextA=a;this.b=nb;this.nextB=b;
    }else{
      const work=this.work;
      for(let j=0;j<h;j++)for(let i=0;i<w;i++){
        const k=j*w+i,x=this.x[k],y=this.y[k],u=x*c-y*s,v=x*s+y*c;
        const vx=d.flow*(.65*sin(2.3*v+p*.31)+.35*cos(1.7*u-p*.2))*w/128;
        const vy=d.flow*(-.65*sin(2.3*u-p*.28)+.35*sin(1.9*v+p*.19))*h/64;
        work[k]=sample(a,i-vx,j-vy,w,h);
      }
      for(let j=0;j<h;j++)for(let i=0;i<w;i++){
        const k=j*w+i,x=this.x[k],y=this.y[k],u=x*c-y*s,v=x*s+y*c;
        const advected=work[k]+d.diffusion*lap(work,i,j,w,h);
        const feedback=this.kind==="feedback"?(advected-.5)*l.sym*.7:0;
        const forcing=.5+.5*sin(f*u+p+feedback+(1+l.warp*2)*cos(f*v*.6-p*.7));
        const injection=.5+(forcing-.5)*d.excitation;
        na[k]=clamp(advected*d.memory+injection*(1-d.memory),0,1);
      }
      this.a=na;this.nextA=a;
    }
  }
  field(){
    if(this.kind!=="reaction"&&this.kind!=="membrane")return this.a;
    const out=this.work;
    for(let k=0;k<out.length;k++)out[k]=this.kind==="reaction"?clamp(this.b[k]*2.6,0,1):.5+.5*tanh(this.a[k]*4);
    return out;
  }
  get bytes(){return this.a.byteLength+this.b.byteLength+this.nextA.byteLength+this.nextB.byteLength+this.work.byteLength+this.x.byteLength+this.y.byteLength+this.previous.byteLength;}
}

function compileReactive(input){
  if(object(input)&&input.version===1){
    const renderV1=compileV1(structuredClone(input));
    const render=(scene,cols,rows,t,mod=1,layers=null)=>{
      if(layers!==null)throw new Error("v1 resolved layers are unsupported; use a v2 document");
      return renderV1(scene,cols,rows,t,mod);
    };
    render.reset=()=>{};
    Object.defineProperty(render,"stats",{get:()=>({simulation_steps:0,skipped_steps:0,states:0,state_bytes:0,clocks:0})});
    return render;
  }
  validateFields(input);
  const doc=structuredClone(input),tables=new Map(Object.entries(doc.palettes).map(([name,colors])=>[name,table(colors)]));
  const states=new Map(),clocks=new Map(),grids=new Map();
  const stats={simulation_steps:0,skipped_steps:0,warm_starts:0,backward_resets:0,evictions:0,last_steps:0};
  function discardSlot(slot,eviction=false){
    const prefix=slot+":";
    for(const key of states.keys())if(key.startsWith(prefix)){states.delete(key);if(eviction)stats.evictions++;}
  }
  function cachedGrid(cols,rows){
    const key=cols+":"+rows;
    if(grids.has(key)){const g=grids.get(key);grids.delete(key);grids.set(key,g);return g;}
    const g=grid(cols,rows);grids.set(key,g);if(grids.size>4)grids.delete(grids.keys().next().value);return g;
  }
  function temporal(scene,index,l,cols,rows,t,mod,previous,clock){
    const seed=((doc.scenes[scene].seed??0)+Math.imul(index,0x9e3779b9))>>>0;
    const prefix=scene+":"+index+":",key=prefix+l.kind+":"+cols+":"+rows+":"+seed;
    for(const old of states.keys())if(old.startsWith(prefix)&&old!==key)states.delete(old);
    let state=states.get(key);
    if(!state||t<state.lastTime-1e-9){
      if(state)stats.backward_resets++;
      state=new State(l.kind,cols,rows,seed,t,l,mod,clock);states.set(key,state);stats.warm_starts++;
      if(states.size>MAX_STATES){states.delete(states.keys().next().value);stats.evictions++;}
    }
    states.delete(key);states.set(key,state);
    const target=floor(t*SIM_HZ+1e-8),needed=max(0,target-state.tick),steps=min(MAX_STEPS,needed);
    if(needed>steps){stats.skipped_steps+=needed-steps;state.tick=target-steps;}
    for(let k=0;k<steps;k++){state.tick++;state.step(l,state.tick/SIM_HZ,mod,clock);}
    state.lastTime=t;stats.simulation_steps+=steps;stats.last_steps+=steps;
    const src=state.field(),out=new Float64Array(cols*rows),fraction=clamp(t*SIM_HZ-target,0,1);
    for(let j=0;j<rows;j++)for(let i=0;i<cols;i++){
      const k=j*cols+i;let q;
      if(state.cols===cols&&state.rows===rows)q=state.previous[k]*(1-fraction)+src[k]*fraction;
      else{
        const sx=(i+.5)*state.cols/cols-.5,sy=(j+.5)*state.rows/rows-.5;
        q=sample(state.previous,sx,sy,state.cols,state.rows,false)*(1-fraction)+sample(src,sx,sy,state.cols,state.rows,false)*fraction;
      }
      if(l.couple)q=clamp(q+.15*l.couple*(previous[k]-.5),0,1);out[k]=q;
    }
    return out;
  }
  function render(scene,cols,rows,t,mod=1,resolvedLayers=null){
    bounded(t,0,1e7);bounded(mod,0,2);
    if(!Number.isInteger(scene)||scene<0||scene>=doc.scenes.length)throw new Error("invalid scene");
    const {x,y}=cachedGrid(cols,rows),layers=resolvedLayers===null?doc.scenes[scene].layers:validateLayers(resolvedLayers,doc.palettes);
    if(layers.length!==doc.scenes[scene].layers.length)throw new Error("resolved layer count cannot change");
    const count=cols*rows,rgb=new Float64Array(count*3);let previous=new Float64Array(count).fill(.5);
    stats.last_steps=0;
    for(let index=0;index<layers.length;index++){
      const l=layers[index],clockKey=scene+":"+index;let clock=clocks.get(clockKey);
      if(clock&&clock.kind!==l.kind)discardSlot(clockKey);
      if(!clock||t<clock.end-1e-9){
        clock=new Clock(t,l);clocks.set(clockKey,clock);
        if(clocks.size>MAX_STATES){const evicted=clocks.keys().next().value;clocks.delete(evicted);discardSlot(evicted,true);}
      }else clock.advance(t,l);
      clocks.delete(clockKey);clocks.set(clockKey,clock);
      let q;
      if(STATEFUL.has(l.kind))q=temporal(scene,index,l,cols,rows,t,mod,previous,clock);
      else{
        q=new Float64Array(count);
        const c=cos(l.angle),s=sin(l.angle),base=phase(l,t,mod,clock),f=l.f,w=l.warp*.2;
        for(let k=0;k<count;k++){
          const u=x[k]*c-y[k]*s,v=x[k]*s+y[k]*c,p=base+l.couple*previous[k];
          q[k]=clamp((analytic(l.kind,u+w*sin(f*v*.55+p),v+w*cos(f*u*.55-p),p,f,l.sym)+1)*.5,0,1);
        }
      }
      const lut=tables.get(l.palette),w=l.weight,cycle=clock.phase1[1];
      for(let k=0;k<count;k++){
        const z=q[k]+cycle,pos=(z-floor(z))*256,entry=floor(pos),frac=pos-entry,c0=lut[entry],c1=lut[(entry+1)%256];
        for(let channel=0;channel<3;channel++){
          const c=c0[channel]*(1-frac)+c1[channel]*frac,at=k*3+channel;
          if(l.op==="mix")rgb[at]=rgb[at]*(1-w)+c*w;
          else if(l.op==="add")rgb[at]+=c*w;
          else if(l.op==="multiply")rgb[at]*=1-w+w*c/255;
          else rgb[at]*=1-w+w*q[k];
        }
      }
      previous=q;
    }
    const out=new Uint8Array(count*3);for(let k=0;k<out.length;k++)out[k]=floor(clamp(rgb[k],0,255)+.5);return out;
  }
  render.reset=()=>{states.clear();clocks.clear();for(const key of Object.keys(stats))stats[key]=0;};
  Object.defineProperty(render,"stats",{get:()=>({...stats,states:states.size,clocks:clocks.size,state_bytes:[...states.values()].reduce((n,s)=>n+s.bytes,0),state_cells:[...states.values()].reduce((n,s)=>n+s.cols*s.rows,0),max_steps_per_layer:MAX_STEPS,simulation_hz:SIM_HZ,max_state_cells:MAX_STATES*SIM_MAX_COLS*SIM_MAX_ROWS})});
  return render;
}
export {compileReactive,validateLayers,KINDS,STATEFUL,BOUNDS,DYNAMICS_BOUNDS,DYNAMICS_DEFAULTS,SIM_HZ,MAX_STEPS};
