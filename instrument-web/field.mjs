/* Experimental PlasmaTerm v1 field contract; GPL-3.0. */
const KINDS=["harmonic","radial","angular","nested","vortex","anisotropic","cellular","fractal","filament","caustic"], OPS=["mix","add","multiply","mask"], BOUNDS={"f":[0.1,40],"rate":[-4,4],"angle":[-7,7],"phase":[-100,100],"warp":[0,1],"sym":[1,16],"weight":[0,1],"cycle":[-1,1],"depth":[0,2],"lfo":[0,4],"couple":[-4,4]};
function bounded(n,a,b){if(typeof n!=="number"||!Number.isFinite(n)||n<a||n>b)throw new Error("invalid number");return n}

function exact(o,ks){return o!==null&&typeof o==="object"&&!Array.isArray(o)&&Object.keys(o).length===ks.length&&ks.every(k=>Object.prototype.hasOwnProperty.call(o,k))}

function nameOk(n){return typeof n==="string"&&n.length>=1&&n.length<=64}

function validate(doc){
 if(!exact(doc,["version","palettes","scenes"])||doc.version!==1)throw new Error("invalid document");
 const p=doc.palettes,s=doc.scenes;
 if(p===null||typeof p!=="object"||Array.isArray(p)||Object.keys(p).length<1||Object.keys(p).length>64)throw new Error("invalid palettes");
 for(const [k,v] of Object.entries(p))if(!nameOk(k)||!Array.isArray(v)||v.length<2||v.length>256||!v.every(c=>typeof c==="string"&&/^[0-9a-fA-F]{6}$/.test(c)))throw new Error("invalid palette");
 if(!Array.isArray(s)||s.length<1||s.length>64)throw new Error("invalid scenes");
 const names=new Set();
 for(const scene of s){
  if(!exact(scene,["name","layers"])||!nameOk(scene.name)||names.has(scene.name)||!Array.isArray(scene.layers)||scene.layers.length<1||scene.layers.length>4)throw new Error("invalid scene");
  names.add(scene.name);
  for(const l of scene.layers){
   if(!exact(l,[...Object.keys(BOUNDS),"kind","palette","op"])||!KINDS.includes(l.kind)||!OPS.includes(l.op)||typeof l.palette!=="string"||!Object.prototype.hasOwnProperty.call(p,l.palette))throw new Error("invalid layer");
   for(const [k,[a,b]] of Object.entries(BOUNDS))bounded(l[k],a,b);
   if(!Number.isInteger(l.sym))throw new Error("sym must be integral");
  }
 }
 return doc
}

function table(anchors){
 const rgb=anchors.map(c=>[0,2,4].map(i=>parseInt(c.slice(i,i+2),16)));
 if(rgb.length===256)return rgb;
 return Array.from({length:256},(_,j)=>{const pos=j*rgb.length/256,i=Math.floor(pos),a=pos-i;return rgb[i].map((c,k)=>c*(1-a)+rgb[(i+1)%rgb.length][k]*a)})
}

function field(kind,x,y,p,f,sym){
 const {sin,cos,hypot,atan2,exp,abs}=Math,r=hypot(x,y),a=atan2(y,x);
 switch(kind){
 case "harmonic":return (sin(f*x+p)+sin(f*y-p*0.8)+sin(f*(x+y)*0.7+p*0.4))/3;
 case "radial":return sin(f*r-p+0.8*cos(3*a));
 case "angular":return cos(sym*a+p)*sin(f*r-p*0.35);
 case "nested":return sin(f*x+p+2*sin(f*y*0.7-p))*cos(f*y*0.55+p*0.4);
 case "vortex":return sin(f*r+sym*a+p+2*cos(f*r*0.3-p));
 case "anisotropic":return sin(f*x+p)*cos(f*y*0.27-p*0.4);
 case "cellular":return 1-2*abs(sin(f*x+p)*sin(f*y-p*0.6));
 case "fractal":return (sin(f*(x+y)+p)+0.5*sin(2*f*(x-y)-p)+0.25*sin(4*f*r+p*0.5))/1.75;
 case "filament":return 2*exp(-12*sin(f*x+p+2*cos(f*y-p))**2)-1;
 case "caustic":return cos(f*r+p+3*sin(f*x*0.6-p))*cos(f*y-p*0.8);
 default:throw new Error("unknown field");
 }
}

function clamp(x,a,b){return Math.max(a,Math.min(b,x))}

function compile(doc){
 validate(doc);
 const tables=new Map(Object.entries(doc.palettes).map(([k,v])=>[k,table(v)]));
 return function render(scene,cols,rows,t,mod=1){
  bounded(t,0,1e7);bounded(mod,0,2);
  if(!Number.isInteger(scene)||scene<0||scene>=doc.scenes.length||!Number.isInteger(cols)||!Number.isInteger(rows)||cols<1||cols>400||rows<1||rows>200)throw new Error("invalid viewport or scene");
  const s=Math.max(cols,2*rows)/2,out=new Uint8Array(cols*rows*3);
  const layers=doc.scenes[scene].layers.map(l=>({l,c:Math.cos(l.angle),s:Math.sin(l.angle),p:t*l.rate+l.phase+mod*l.depth*Math.sin(2*Math.PI*l.lfo*t),lut:tables.get(l.palette)}));
  for(let j=0;j<rows;j++)for(let i=0;i<cols;i++){
   const x=(i+0.5-cols/2)/s,y=(j+0.5-rows/2)*2/s;
   let previous=0,red=0,green=0,blue=0;
   for(const {l,c,s,p:phase,lut} of layers){
    const u=x*c-y*s,v=x*s+y*c,p=phase+l.couple*previous,f=l.f;
    const xw=u+l.warp*0.2*Math.sin(f*v*0.55+p),yw=v+l.warp*0.2*Math.cos(f*u*0.55-p);
    const q=clamp((field(l.kind,xw,yw,p,f,l.sym)+1)*0.5,0,1);
    const z=q+t*l.cycle,pos=(z-Math.floor(z))*256,k=Math.floor(pos),a=pos-k;
    const c0=lut[k],c1=lut[(k+1)%256],R=c0[0]*(1-a)+c1[0]*a,G=c0[1]*(1-a)+c1[1]*a,B=c0[2]*(1-a)+c1[2]*a,w=l.weight;
    if(l.op==="mix"){red=red*(1-w)+R*w;green=green*(1-w)+G*w;blue=blue*(1-w)+B*w}
    else if(l.op==="add"){red+=R*w;green+=G*w;blue+=B*w}
    else if(l.op==="multiply"){red*=1-w+w*R/255;green*=1-w+w*G/255;blue*=1-w+w*B/255}
    else{const m=1-w+w*q;red*=m;green*=m;blue*=m}
    previous=q;
   }
   const k=3*(j*cols+i);out[k]=Math.floor(clamp(red,0,255)+0.5);out[k+1]=Math.floor(clamp(green,0,255)+0.5);out[k+2]=Math.floor(clamp(blue,0,255)+0.5);
  }
  return out
 }
}
export {compile,validate,table};
