import assert from 'node:assert/strict';
import {EVENT_RULES,eventRules,enduranceLaps,courseChecks} from './event-rules.ts';
import {makeSlalom,moveSlalom,rotateSlalom,slalomFits} from './slalom.ts';
import {makeGate,distance,boundaryGates,startGate} from './geometry.ts';
import {appendReference} from './references.ts';
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-7,`${a} != ${b}`);
assert.equal(eventRules('free'),null);
assert.equal(EVENT_RULES.autocross.width,3.5);assert.equal(EVENT_RULES.endurance.width,4.5);
assert.equal(EVENT_RULES.autocross.straightWide,45);assert.equal(EVENT_RULES.autocross.straightHairpin,60);
assert.equal(EVENT_RULES.endurance.straightWide,61);assert.equal(EVENT_RULES.endurance.straightHairpin,77);
assert.deepEqual([EVENT_RULES.autocross.turnMin,EVENT_RULES.autocross.turnMax],[23,45]);
assert.deepEqual([EVENT_RULES.endurance.turnMin,EVENT_RULES.endurance.turnMax],[30,54]);
for(const mode of ['autocross','endurance']){
 const rules=EVENT_RULES[mode],scale=10;
 for(const spacing of [rules.slalomMin,rules.slalomDefault,rules.slalomMax])for(const angle of [0,.37,-Math.PI/2]){
  const row=makeSlalom({x:600,y:600},angle,4,spacing*scale,rules.width*scale,1,'row');
  assert.deepEqual(row.map(g=>g.pass),[1,-1,1,-1]);
  for(let i=1;i<row.length;i++)near(distance(row[i-1].left,row[i].left)/scale,spacing);
  assert.ok(courseChecks(row,scale,mode,'wide').every(c=>c.ok));
  const edges=boundaryGates(row,1);
  for(const g of edges)near(distance(g.left,g.right)/scale,rules.width);
  const rotated=rotateSlalom(row,'row',.29),moved=moveSlalom(rotated,'row',23,-17);
  for(let i=1;i<moved.length;i++)near(distance(moved[i-1].left,moved[i].left)/scale,spacing);
  assert.ok(courseChecks(moved,scale,mode,'wide').every(c=>c.ok));
  assert.ok(slalomFits(row,2000,2000));
  assert.ok(!slalomFits(moveSlalom(row,'row',-2000,0),2000,2000));
  const appended=appendReference(row,row);assert.notEqual(appended[0].slalomGroup,appended[4].slalomGroup);
 }
 const bad=makeSlalom({x:500,y:500},0,4,(rules.slalomMin-1)*scale,rules.width*scale,1,'bad');
 assert.equal(courseChecks(bad,scale,mode,'wide')[0].ok,false);
 const notStraight=makeSlalom({x:500,y:500},0,4,rules.slalomDefault*scale,rules.width*scale,1,'bad');
 notStraight[1].left.y+=10;notStraight[1].right.y+=10;
 assert.equal(courseChecks(notStraight,scale,mode,'wide')[0].ok,false);
 const narrow=[makeGate({x:200,y:200},'Center',(rules.width-.1)*scale,0)];
 assert.equal(courseChecks(narrow,scale,mode,'wide')[0].ok,false);
 const straight=[0,20,40,50].map(x=>makeGate({x:x*scale,y:100},'Center',rules.width*scale,Math.PI/2));
 assert.equal(courseChecks(straight,scale,'autocross','wide').find(c=>c.label==='Straight runs').ok,false);
 assert.equal(courseChecks(straight,scale,'autocross','hairpin').find(c=>c.label==='Straight runs').ok,true);
}
const a=makeGate({x:0,y:0},'Center',40,0),b=makeGate({x:1000,y:0},'Center',40,0);
assert.equal(enduranceLaps([a,b],10),null);
const loop=[a,b,startGate(a)],stats=enduranceLaps(loop,10);
near(stats.lapLength,200);assert.equal(stats.laps,110);near(stats.total,22000);
const shorter=[a,makeGate({x:950,y:0},'Center',40,0),startGate(a)];
assert.equal(enduranceLaps(shorter,10).laps,116);assert.ok(enduranceLaps(shorter,10).total>=22000);
assert.equal(enduranceLaps([a,a,startGate(a)],10),null);
assert.equal(enduranceLaps([{...a,breakBefore:true},b,startGate(a)],10),null);
console.log('Event presets, minimum widths, straight runs, slalom limits/alignment, group transforms, reference isolation and 22 km laps passed.');
