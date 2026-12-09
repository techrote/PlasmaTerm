/* Presentation invariants independent of a physical terminal. GPL-3.0. */
import assert from "node:assert/strict";
import {ANSI16,XTERM,quantizeFrame,blendFrames,resampleCells,createSubmissionClock} from "./reactive-presentation.mjs";

let cases=0;
function test(name,run){run();cases++;console.log("PASS",name);}

test("submission deadlines retain requested cadence across sixty-hertz callbacks",()=>{
 for(const rate of [15,24,30,40,60]){
  const clock=createSubmissionClock(),submitted=[];
  for(let i=0;i<3600;i++){
   const now=i*1000/60;
   if(clock.due(now,rate))submitted.push(now);
   assert.equal(clock.due(now,rate),false,"one submission per callback timestamp");
  }
  assert.ok(Math.abs(submitted.length-rate*60)<=1,`${rate}: ${submitted.length}`);
  for(let i=1;i<submitted.length;i++){
   // A non-divisor rate alternates adjacent display intervals instead of
   // permanently rounding every requested interval up to a slower cadence.
   const gap=submitted[i]-submitted[i-1],quantum=1000/60;
   assert.ok(gap>=Math.floor(60/rate)*quantum-1e-6);
   assert.ok(gap<=Math.ceil(60/rate)*quantum+1e-6);
  }
 }
});
test("long scheduling stalls skip missed deadlines without catch-up submissions",()=>{
 const clock=createSubmissionClock();assert.equal(clock.due(0,40),true);
 assert.equal(clock.due(1_000_000_000,40),true);
 for(let i=0;i<100;i++)assert.equal(clock.due(1_000_000_000,40),false);
 assert.equal(clock.due(1_000_000_001,40),false);
 assert.equal(clock.due(1_000_000_024,40),false);
 assert.equal(clock.due(1_000_000_025,40),true);
});
test("submission cap changes and explicit resets start a fresh bounded deadline",()=>{
 const clock=createSubmissionClock();assert.equal(clock.due(0,24),true);
 assert.equal(clock.due(10,24),false);assert.equal(clock.due(20,40),true);
 assert.equal(clock.due(20,60),false);assert.equal(clock.due(44,40),false);
 assert.equal(clock.due(45,40),true);clock.reset();assert.equal(clock.due(45,40),true);
 assert.equal(clock.due(1,40),true);assert.equal(clock.due(1,40),false);
 for(const [now,rate] of [[NaN,30],[Infinity,30],[-1,30],[0,0],[0,121],[0,NaN]])assert.throws(()=>clock.due(now,rate));
});
test("exact truecolour and deterministic palette modes",()=>{
 const rgb=Uint8Array.from(Array.from({length:256*3},(_,i)=>(i*73+19)%256));
 assert.deepEqual(quantizeFrame(rgb,"truecolor",256),rgb);
 for(const mode of ["truecolor","ansi256","ansi16"])assert.deepEqual(quantizeFrame(rgb,mode),quantizeFrame(rgb,mode));
});
test("fixed xterm quantisation chooses a globally nearest allowed entry",()=>{
 const pixels=Uint8Array.from(Array.from({length:256*3},(_,i)=>(i*71+13)%256)),actual=quantizeFrame(pixels,"ansi256");
 for(let p=0;p<pixels.length;p+=3){
  const distance=c=>(pixels[p]-c[0])**2+(pixels[p+1]-c[1])**2+(pixels[p+2]-c[2])**2;
  assert.equal(distance(actual.slice(p,p+3)),Math.min(...XTERM.slice(16).map(distance)));
 }
});
test("ANSI16 output always belongs to conventional sixteen-colour set",()=>{
 const rgb=Uint8Array.from(Array.from({length:999},(_,i)=>(i*37)%256)),out=quantizeFrame(rgb,"ansi16");
 for(let i=0;i<out.length;i+=3)assert.ok(ANSI16.some(c=>c.every((v,j)=>v===out[i+j])));
});
test("channel levels retain endpoints with bounded rounding error",()=>{
 const rgb=Uint8Array.from(Array.from({length:768},(_,i)=>i%256));
 for(const levels of [2,8,32,64,128,256]){
  const out=quantizeFrame(rgb,"truecolor",levels),bound=Math.ceil(255/(2*(levels-1)));
  for(let i=0;i<rgb.length;i++)assert.ok(Math.abs(out[i]-rgb[i])<=bound);
  assert.equal(out[0],0);assert.equal(out[255],255);
 }
});
test("morph endpoints and interrupted morph start preserve exact displayed frame",()=>{
 const a=Uint8Array.of(0,33,255,100,200,40),b=Uint8Array.of(255,65,0,101,100,255),c=Uint8Array.of(50,60,70,80,90,100);
 assert.deepEqual(blendFrames(a,b,0),a);assert.deepEqual(blendFrames(a,b,1),b);
 const displayed=blendFrames(a,b,.37);assert.deepEqual(blendFrames(displayed,c,0),displayed);
 const middle=blendFrames(a,b,.5);assert.deepEqual(middle,Uint8Array.of(128,49,128,101,150,148));
});
test("cell resampling retains uniform colours and exact identity",()=>{
 const rgb=Uint8Array.from([1,2,3,4,5,6,7,8,9,10,11,12]);
 assert.deepEqual(resampleCells(rgb,2,2,2,2),rgb);
 const uniform=Uint8Array.from(Array.from({length:8*4*3},(_,i)=>[14,28,56][i%3]));
 assert.deepEqual(resampleCells(uniform,8,4,13,7),Uint8Array.from(Array.from({length:13*7*3},(_,i)=>[14,28,56][i%3])));
});
test("bounded input refusal",()=>{
 for(const run of [()=>quantizeFrame(new Float64Array(3)),()=>quantizeFrame(new Uint8Array(4)),()=>quantizeFrame(new Uint8Array(3),"html"),()=>quantizeFrame(new Uint8Array(3),"truecolor",1),()=>blendFrames(new Uint8Array(3),new Uint8Array(6),.5),()=>blendFrames(new Uint8Array(3),new Uint8Array(3),NaN),()=>resampleCells(new Uint8Array(3),1,1,401,1)])assert.throws(run);
});
console.log(JSON.stringify({suite:"reactive-presentation",passed:cases}));
