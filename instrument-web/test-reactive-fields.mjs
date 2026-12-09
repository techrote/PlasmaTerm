import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {compileReactive,validateLayers,KINDS,STATEFUL} from "./reactive-fields.mjs";

if(process.argv.includes("--samples")){
  const input=JSON.parse(readFileSync(0,"utf8")),out={};
  const timeline=[...new Set([...Array.from({length:Math.floor(Math.max(...input.ticks))+1},(_,i)=>i),...input.ticks])].sort((a,b)=>a-b);
  for(let scene=0;scene<input.doc.scenes.length;scene++){
    const render=compileReactive(input.doc);
    for(const tick of timeline){
      const rgb=render(scene,input.cols,input.rows,tick/60);
      if(input.ticks.includes(tick))out[scene+":"+tick]=Array.from(rgb);
    }
  }
  process.stdout.write(JSON.stringify(out));
}else{
  const base={kind:"harmonic",palette:"ink",op:"mix",f:9,rate:.63,angle:.31,phase:.2,warp:.32,sym:5,weight:1,cycle:.011,depth:.24,lfo:.073,couple:0};
  const doc={version:2,palettes:{ink:["020712","17304c","2f9299","e1e8ab","e66a57","291d40"]},scenes:KINDS.map(kind=>({name:kind,seed:0xABC123,layers:[{...base,kind,dynamics:{memory:.978,flow:.8,diffusion:.13,feed:.036,kill:.061,excitation:.85}}]}))};
  for(let scene=0;scene<KINDS.length;scene++){
    const render=compileReactive(doc),first=render(scene,37,17,0);let last;
    for(let tick=1;tick<=120;tick++)last=render(scene,37,17,tick/60);
    assert.notDeepEqual(first,last);assert.deepEqual(last,render(scene,37,17,2));
    const stats=render.stats;render(scene,37,17,2);assert.equal(render.stats.simulation_steps,stats.simulation_steps);
    render.reset();let replay;for(let tick=0;tick<=120;tick++)replay=render(scene,37,17,tick/60);assert.deepEqual(last,replay);
    if(STATEFUL.has(KINDS[scene])){
      const slower=compileReactive(doc);let alternate;for(let tick=0;tick<=60;tick++)alternate=slower(scene,37,17,tick/30);
      assert(Math.max(...alternate.map((v,i)=>Math.abs(v-last[i])))<=1);
      assert.equal(slower.stats.skipped_steps,0);assert.equal(slower.stats.simulation_steps,120);
      render(scene,37,17,100);assert.equal(render.stats.last_steps,8);assert(render.stats.skipped_steps>0);
    }
    const modified=structuredClone(doc.scenes[scene].layers),clockTest=compileReactive(doc);
    const late=clockTest(scene,37,17,1234.5,1,modified);Object.assign(modified[0],{rate:-4,cycle:-1,lfo:4});
    assert.deepEqual(late,clockTest(scene,37,17,1234.5,1,modified));
  }
  {
    const scene=KINDS.indexOf("flow"),local=structuredClone(doc),l=local.scenes[scene].layers[0];
    Object.assign(l,{rate:0,cycle:0,depth:0});l.dynamics.memory=.8;
    const render=compileReactive(local),initial=render(scene,64,32,0);
    assert.deepEqual(initial,render(scene,64,32,1/60));
    const quarter=render(scene,64,32,1.25/60),half=render(scene,64,32,1.5/60);
    assert.notDeepEqual(initial,quarter);assert.notDeepEqual(quarter,half);assert.equal(render.stats.simulation_steps,1);
    const almost=render(scene,64,32,(2-1e-6)/60),next=render(scene,64,32,2/60);
    assert(Math.max(...next.map((v,i)=>Math.abs(v-almost[i])))<=1);
    const layers=structuredClone(local.scenes[scene].layers);
    layers[0].kind="harmonic";render(scene,64,32,3/60,1,layers);assert.equal(render.stats.states,0);
    layers[0].kind="flow";render(scene,64,32,4/60,1,layers);assert.equal(render.stats.warm_starts,2);
  }
  {
    // A one-cell, unforced membrane isolates its uniform displacement mode.
    // With velocity damping alone the initial offset never returns to rest.
    const quiet={version:2,palettes:{gray:Array.from({length:256},(_,i)=>i.toString(16).padStart(2,"0").repeat(3))},
      scenes:[structuredClone(doc.scenes[KINDS.indexOf("membrane")])]};
    const layer=quiet.scenes[0].layers[0];
    Object.assign(layer,{palette:"gray",rate:0,cycle:0,depth:0,lfo:0,phase:1.1});
    Object.assign(layer.dynamics,{memory:.995,excitation:0});
    const render=compileReactive(quiet),initial=render(0,1,1,0);let rested;
    assert.notEqual(initial[0],128);
    for(let tick=8;tick<=2400;tick+=8)rested=render(0,1,1,tick/60);
    assert.deepEqual(Array.from(rested),[128,128,128]);
    assert.equal(render.stats.simulation_steps,2400);assert.equal(render.stats.skipped_steps,0);
  }
  for(const bad of [NaN,Infinity,true,50]){
    const layers=structuredClone(doc.scenes[0].layers);layers[0].f=bad;
    assert.throws(()=>validateLayers(layers,doc.palettes));
  }
  const render=compileReactive(doc);assert.throws(()=>render(0,401,1,0));assert.throws(()=>render(0,1,201,0));assert.throws(()=>render(0,1,1,-1));
  const numeric=structuredClone(doc);numeric.version=2.0;numeric.scenes[0].seed=11256099.0;
  compileReactive(numeric)(0.0,32.0,16.0,0);
  for(const seed of [true,1.5,Infinity,-1,2**32]){const d=structuredClone(doc);d.scenes[0].seed=seed;assert.throws(()=>compileReactive(d));}
  const unicode=structuredClone(doc),longName="\u{1f30c}".repeat(64);
  unicode.palettes[longName]=unicode.palettes.ink;delete unicode.palettes.ink;
  for(const scene of unicode.scenes){scene.name=longName;scene.layers[0].palette=longName;}
  compileReactive(unicode)(0,32,16,0);
  for(const name of ["\u{1f30c}".repeat(65),"\ud800","\udfff"]){
    const d=structuredClone(doc);d.scenes[0].name=name;assert.throws(()=>compileReactive(d));
    const p=structuredClone(doc);p.palettes[name]=p.palettes.ink;delete p.palettes.ink;assert.throws(()=>compileReactive(p));
  }
  const invalid=structuredClone(doc);invalid.scenes[0].layers[0].dynamics.memory=1;assert.throws(()=>compileReactive(invalid));
  const original=JSON.parse(readFileSync(new URL("../instrument-v1.json",import.meta.url),"utf8"));
  const legacy=compileReactive(original);assert.equal(legacy(0,41,19,.75).length,41*19*3);assert.equal(legacy.stats.states,0);
  assert.throws(()=>legacy(0,41,19,0,1,original.scenes[0].layers));
  console.log("Reactive JavaScript: 16 families, replay, fixed steps, fractional readout, bounded catch-up, kind edits, oscillator continuity, membrane mean recovery and schema refusal PASS");
}
