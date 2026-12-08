import assert from "node:assert/strict";
import fs from "node:fs";
import {compileModulation,validateModulation,validateChannels} from "./reactive-modulation.mjs";

if(process.argv.includes("--evaluate")){
  const input=JSON.parse(fs.readFileSync(0,"utf8")),evaluate=compileModulation(input.config);
  process.stdout.write(JSON.stringify(input.frames.map(f=>evaluate(f.time,input.layers,f.external))));
}else{
  const signal={id:"wave",type:"lfo",wave:"sine",rate:1,phase:0};
  const route={source:"wave",layer:0,parameter:"warp",amount:.25,offset:0,smoothing:0};
  const config={version:1,signals:[signal],routes:[route]};
  const evaluate=compileModulation(config),layers=[{warp:.5}];
  assert.equal(evaluate(.25,layers).layers[0].warp,.75);
  assert.equal(evaluate(.75,layers).layers[0].warp,.25);
  assert.equal(layers[0].warp,.5);
  assert.throws(()=>validateModulation({...config,version:2}));
  assert.throws(()=>validateModulation({...config,routes:[{...route,parameter:"sym"}]}));
  assert.throws(()=>validateModulation({...config,routes:[{...route,source:{}}]}));
  assert.throws(()=>validateModulation({...config,signals:[{...signal,seed:null}]}));
  assert.throws(()=>validateChannels(JSON.parse('{"__proto__":0}')));
  assert.throws(()=>validateChannels({energy:NaN}));
  assert.throws(()=>validateChannels({energy:true}));
  const external={id:"wave",type:"external",channel:"energy",fallback:0};
  const filtered=compileModulation({...config,signals:[external],routes:[{...route,amount:1,smoothing:.5}]});
  filtered(0,[{warp:0}],{energy:0});
  const value=filtered(.25,[{warp:0}],{energy:1}).layers[0].warp;
  assert(Math.abs(value-(1-Math.exp(-.5)))<1e-14);
  assert.equal(filtered(.25,[{warp:0}],{energy:-1}).layers[0].warp,value);
  assert.equal(filtered(.1,[{warp:0}],{energy:.2}).layers[0].warp,.2);
  console.log(JSON.stringify({suite:"reactive-modulation",passed:13}));
}
