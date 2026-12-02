import assert from 'node:assert/strict';
import {makeGate,snapGate,distance,middle} from './geometry.ts';
for(const mode of ['Left','Center','Right'])for(const angle of [0,.4,Math.PI/2,Math.PI]){
 const p={x:500,y:500},g=makeGate(p,mode,178.71,angle);
 assert.ok(Math.abs(distance(g.left,g.right)-178.71)<1e-8);
 const a=mode==='Center'?middle(g):mode==='Left'?g.left:g.right;
 assert.ok(distance(a,p)<1e-8);
 const snapped=snapGate(g,[{x:g.left.x+3,y:g.left.y+4,landmark:'test'}],10,'Left');
 assert.ok(Math.abs(distance(snapped.left,snapped.right)-178.71)<1e-8);
 assert.equal(snapped.left.landmark,'test');
}
const dual=snapGate(makeGate({x:0,y:0},'Left',100,0),[{x:0,y:0,landmark:'a'},{x:100,y:0,landmark:'b'}],5,'Center');
assert.equal(dual.left.landmark,'a');assert.equal(dual.right.landmark,'b');
console.log('Gate geometry: anchor, rotation, fixed width, single and double snapping passed.');

const {outlinePath,isLoop,normalizeLoop,startGate,followStart}=await import('./geometry.ts');
const course=[makeGate({x:100,y:100},'Center',50,0),makeGate({x:180,y:200},'Center',50,.3),makeGate({x:80,y:300},'Center',50,-.2)];
assert.equal(isLoop(course),false);
const loop=[...course,startGate(course[0])];assert.equal(isLoop(loop),true);
assert.equal(normalizeLoop(course,true).length,4);assert.equal(normalizeLoop(loop,true).length,4);
const moved=structuredClone(loop);moved[0].left.x+=20;const followed=followStart(moved);assert.equal(followed.at(-1).left.x,moved[0].left.x);assert.equal(isLoop(followed),true);
const straight=outlinePath(course.map(g=>g.left),false);assert.ok(straight.includes(' L'));assert.ok(!straight.includes(' C'));
const curve=outlinePath(course.map(g=>g.left),true);assert.ok(curve.includes(' C'));assert.ok(curve.endsWith(`${course.at(-1).left.x},${course.at(-1).left.y}`));
assert.ok(outlinePath(loop.map(g=>g.left),true,true).endsWith(' Z'));
console.log('Course outlines and start-node closure/link propagation passed.');

const {boundaryGates}=await import('./geometry.ts');
const weave=[makeGate({x:100,y:0},'Left',50,0),{left:{x:110,y:70},right:{x:110,y:70},anchor:'Center',kind:'slalom',pass:1},{left:{x:110,y:140},right:{x:110,y:140},anchor:'Center',kind:'slalom',pass:-1},makeGate({x:100,y:210},'Left',50,0)];
const original=JSON.stringify(weave),edges=boundaryGates(weave,90);
assert.equal(edges[1].left.x,110);assert.equal(edges[1].right.x,160);
assert.equal(edges[2].left.x,60);assert.equal(edges[2].right.x,110);
assert.equal(JSON.stringify(weave),original);
assert.ok(outlinePath(edges.map(g=>g.left),true).includes('110,70'));
assert.equal(boundaryGates([weave[1]],35)[0].right.x,145);
console.log('Slalom passing sides, adjacent width, fallback width, and immutable stored cones passed.');

const {moveGateTo}=await import('./geometry.ts');
const dragGate=makeGate({x:500,y:500},'Left',50,0),dragSnapshot=JSON.stringify(dragGate);
const groupDrag=moveGateTo(dragGate,'left',{x:520,y:530},false);
assert.deepEqual(groupDrag.left,{x:520,y:530});assert.deepEqual(groupDrag.right,{x:570,y:530});
const shiftDrag=moveGateTo(dragGate,'left',{x:520,y:530},true);
assert.deepEqual(shiftDrag.right,dragGate.right);assert.deepEqual(shiftDrag.left,{x:520,y:530});
const shiftRight=moveGateTo(dragGate,'right',{x:580,y:540},true);assert.deepEqual(shiftRight.left,dragGate.left);
const singleDrag=moveGateTo({...dragGate,kind:'slalom',left:{x:500,y:500},right:{x:500,y:500},pass:-1},'left',{x:540,y:550},true);
assert.deepEqual(singleDrag.left,singleDrag.right);assert.equal(singleDrag.pass,-1);assert.equal(JSON.stringify(dragGate),dragSnapshot);
console.log('Drag semantics: default gate translation, Shift-independent left/right, source immutability, and single slalom cone passed.');

const {visibleGateRuns}=await import('./geometry.ts');
const gatesInOrder=[0,10,20].map(y=>makeGate({x:0,y},'Left',4,0));
const opposite={...gatesInOrder[1],left:gatesInOrder[1].right,right:gatesInOrder[1].left};
assert.deepEqual(visibleGateRuns([gatesInOrder[0],opposite,gatesInOrder[2]]),[gatesInOrder]);
assert.equal(opposite.left.x,4);
assert.deepEqual(visibleGateRuns([gatesInOrder[0],{...opposite,kind:'slalom'},gatesInOrder[2]]),[[gatesInOrder[0]],[gatesInOrder[2]]]);
