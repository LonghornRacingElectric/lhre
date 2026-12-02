import assert from 'node:assert/strict';
import {makeSkidpad,skidpadCones,skidpadTransform,skidpadFits,skidpadLength,SKIDPAD} from './skidpad.ts';
import {distance,makeGate,startGate,isLoop} from './geometry.ts';
import {trackLength,centerPathLength} from './track-length.ts';
import {appendReference,gateRuns,projectReference} from './references.ts';

const near=(a,b,tol=1e-7)=>assert.ok(Math.abs(a-b)<tol,`${a} != ${b}`);
for(const scale of [10,95/6.096,20])for(const angle of [0,.3,Math.PI/2]){
 const g=makeSkidpad({x:800,y:800},scale,angle),cones=skidpadCones(g),tf=skidpadTransform(g);
 near(distance(g.left,g.right)/scale,18.25);
 assert.equal(cones.length,62);
 for(const side of [-1,1])for(const ring of ['inner','outer']){
  const cs=cones.filter(c=>c.group===`${side}:${ring}`);
  assert.equal(cs.length,ring==='inner'?16:13);
  for(const c of cs)near(distance(c.point,side===-1?g.left:g.right)/scale,ring==='inner'?7.625:10.625);
 }
 for(const name of ['entry','exit']){
  const pair=cones.filter(c=>c.group===name);assert.equal(pair.length,2);near(distance(pair[0].point,pair[1].point)/scale,3);
 }
 near(tf.scale,scale);assert.ok(skidpadFits(g,1800,1800));
 assert.ok(!skidpadFits(makeSkidpad({x:2,y:2},scale,angle),1800,1800));
 near(skidpadLength(g,scale),4*Math.PI*18.25+26);
 near(trackLength([g],scale),4*Math.PI*18.25+26);
 near(trackLength(JSON.parse(JSON.stringify([g])),scale),trackLength([g],scale));
 assert.equal(isLoop([g,g,g]),false);
}
const first=makeGate({x:100,y:100},'Center',30,0),second=makeGate({x:100,y:200},'Center',30,0);
near(trackLength([first,second],10),10);
near(trackLength([first,{...second,breakBefore:true}],10),0);
const g=makeSkidpad({x:700,y:700},10);
near(trackLength(appendReference([first,second],[g]),10),10+skidpadLength(g,10));
assert.equal(gateRuns([first,g,second]).length,2);
assert.ok(centerPathLength([{x:0,y:0},{x:100,y:100},{x:200,y:0}])>Math.sqrt(20000)*2);
near(trackLength([first,second,startGate(first)],10),20);
const base={id:'test',lot:'left',gates:[g],closed:false,scale:10};
assert.equal(projectReference(base,'both').placed.length,1);
const outside={...base,gates:[makeSkidpad({x:10,y:10},10)]};
assert.equal(projectReference(outside,'left').placed.length,0);
assert.equal(trackLength([],10),0);
console.log('Skidpad dimensions, cone counts, rotated fit, four-lap distance, breaks, roundtrip and references passed.');
