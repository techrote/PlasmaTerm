import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {compile, table} from "./field.mjs";
const doc=JSON.parse(readFileSync(new URL("../instrument-v1.json",import.meta.url),"utf8"));
const render=compile(doc);
assert.equal(doc.scenes.length,16);
assert.equal(Object.keys(doc.palettes).length,20);
for(let i=0;i<doc.scenes.length;i++){
 const a=render(i,80,32,.75),b=render(i,80,32,.75),c=render(i,80,32,1.75);
 assert.deepEqual(a,b);assert.notDeepEqual(a,c);
}
const invalid=structuredClone(doc);invalid.scenes[0].layers[0].f=Infinity;assert.throws(()=>compile(invalid));
assert.throws(()=>render(0,401,32,0));
const colors=Array.from({length:256},(_,i)=>i.toString(16).padStart(2,"0").repeat(3));
assert.deepEqual(table(colors),colors.map((_,i)=>[i,i,i]));
const samples=[];
for(let i=0;i<doc.scenes.length;i++)for(const t of [0,.75,3.25])samples.push({scene:i,time:t,cols:41,rows:19,rgb:Array.from(render(i,41,19,t))});
process.stdout.write(JSON.stringify(samples));
