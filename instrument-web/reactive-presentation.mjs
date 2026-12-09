/* Deterministic terminal-cell presentation helpers, GPL-3.0. */
export const ANSI16 = [
  [0,0,0],[128,0,0],[0,128,0],[128,128,0],[0,0,128],[128,0,128],[0,128,128],[192,192,192],
  [128,128,128],[255,0,0],[0,255,0],[255,255,0],[0,0,255],[255,0,255],[0,255,255],[255,255,255]
];
const CUBE=[0,95,135,175,215,255];
export const XTERM=[...ANSI16,...CUBE.flatMap(r=>CUBE.flatMap(g=>CUBE.map(b=>[r,g,b]))),...Array.from({length:24},(_,i)=>[8+10*i,8+10*i,8+10*i])];


// A phase-preserving deadline, not a timer or an evolution clock. The caller
// asks at most once per animation callback and integrates actual elapsed time.
// Missed deadlines are skipped with constant work; they never create a queue.
export function createSubmissionClock(){
 let deadline=null,rate=null,previous=null,accepted=null;
 const reset=()=>{deadline=null;rate=null;previous=null;accepted=null;};
 return Object.freeze({reset,due(now,fps){
  if(!Number.isFinite(now)||now<0||!Number.isFinite(fps)||fps<1||fps>120)throw new Error("Invalid submission clock input");
  if(previous!==null&&now<previous)reset();
  previous=now;
  if(accepted===now)return false;
  const interval=1000/fps;
  if(rate!==fps||deadline===null){rate=fps;deadline=now+interval;accepted=now;return true;}
  if(now+.5<deadline)return false;
  deadline+=Math.max(1,Math.floor((now-deadline)/interval)+1)*interval;
  accepted=now;return true;
 }});
}

export function quantizeFrame(rgb,mode="truecolor",levels=64){
 if(!(rgb instanceof Uint8Array||rgb instanceof Uint8ClampedArray)||rgb.length%3||rgb.length>400*200*3)throw new Error("Invalid RGB frame");
 if(!["truecolor","ansi256","ansi16"].includes(mode)||!Number.isInteger(levels)||levels<2||levels>256)throw new Error("Invalid presentation mode");
 const out=new Uint8Array(rgb.length),denominator=levels-1;
 for(let p=0;p<rgb.length;p+=3){
  if(mode==="truecolor"){
   for(let k=0;k<3;k++){const bin=Math.floor((rgb[p+k]*denominator+127)/255);out[p+k]=Math.floor((bin*255+Math.floor(denominator/2))/denominator)}
  }else if(mode==="ansi256"){
   const ci=[0,0,0];let cubeDistance=0;
   for(let k=0;k<3;k++){let best=Infinity;for(let j=0;j<6;j++){const d=Math.abs(rgb[p+k]-CUBE[j]);if(d<best){best=d;ci[k]=j}}cubeDistance+=best*best}
   const gi=Math.max(0,Math.min(23,Math.floor(((rgb[p]+rgb[p+1]+rgb[p+2])/3-8)/10+.5))),gray=8+10*gi;
   const grayDistance=(rgb[p]-gray)**2+(rgb[p+1]-gray)**2+(rgb[p+2]-gray)**2;
   const color=grayDistance<cubeDistance?[gray,gray,gray]:[CUBE[ci[0]],CUBE[ci[1]],CUBE[ci[2]]];
   out.set(color,p);
  }else{
   let best=Infinity,index=0;
   for(let j=0;j<16;j++){const c=ANSI16[j],d=(rgb[p]-c[0])**2+(rgb[p+1]-c[1])**2+(rgb[p+2]-c[2])**2;if(d<best){best=d;index=j}}
   out.set(ANSI16[index],p);
  }
 }
 return out;
}

export function blendFrames(a,b,fraction){
 if(a.length!==b.length||!Number.isFinite(fraction)||fraction<0||fraction>1)throw new Error("Invalid transition");
 const w=fraction*fraction*(3-2*fraction),out=new Uint8Array(b.length);
 for(let i=0;i<b.length;i++)out[i]=Math.floor(a[i]*(1-w)+b[i]*w+.5);
 return out;
}

export function resampleCells(rgb,oldCols,oldRows,cols,rows){
 for(const [n,limit] of [[oldCols,400],[cols,400],[oldRows,200],[rows,200]])if(!Number.isInteger(n)||n<1||n>limit)throw new Error("Invalid cell dimensions");
 if(rgb.length!==oldCols*oldRows*3)throw new Error("Invalid source frame");
 const out=new Uint8Array(cols*rows*3);
 for(let y=0;y<rows;y++)for(let x=0;x<cols;x++){
  const i=3*(Math.min(oldRows-1,Math.floor((y+.5)*oldRows/rows))*oldCols+Math.min(oldCols-1,Math.floor((x+.5)*oldCols/cols))),j=3*(y*cols+x);
  out[j]=rgb[i];out[j+1]=rgb[i+1];out[j+2]=rgb[i+2];
 }
 return out;
}
