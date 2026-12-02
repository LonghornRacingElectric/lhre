import assert from 'node:assert/strict';
import {courseViolations} from './rule-violations.ts';
import {ruleBreakerTrack} from './rule-breaker.ts';
import {makeGate,startGate,deleteGates} from './geometry.ts';
const scale=95/6.096,fixture=ruleBreakerTrack(scale);
const codes=gs=>courseViolations(gs,scale,'autocross','wide').map(i=>i.code).sort();
assert.deepEqual(codes(fixture.gates),['width','straight','turn-small','turn-large','hairpin','slalom-close','slalom-wide','slalom-line','slalom-width'].sort());
assert.equal(courseViolations(fixture.gates,scale,'free','wide').length,0);
for(const issue of courseViolations(fixture.gates,scale,'autocross','wide')){
 assert.ok(issue.indices.length&&issue.points.length);
 assert.ok(Number.isFinite(issue.point.x)&&Number.isFinite(issue.point.y));
 assert.ok(issue.indices.every(i=>i>=0&&i<fixture.gates.length));
}
const angle=.41,move=p=>({x:2000+(p.x-1200)*Math.cos(angle)-(p.y-700)*Math.sin(angle),y:800+(p.x-1200)*Math.sin(angle)+(p.y-700)*Math.cos(angle)});
const transformed=fixture.gates.map(g=>({...g,left:move(g.left),right:move(g.right)}));
assert.deepEqual(codes(transformed),codes(fixture.gates),'Rotation and translation must not change violations');
function arc(radius,sweep=Math.PI/2,count=7,width=3.5){return Array.from({length:count},(_,i)=>{const a=sweep*i/(count-1);return makeGate({x:(40+radius*Math.cos(a))*scale,y:(40+radius*Math.sin(a))*scale},'Center',width*scale,a)})}
assert.equal(codes(arc(15)).length,0,'30 m constant turn should be accepted');
assert.equal(codes(arc(6))[0],'turn-small');
assert.equal(codes(arc(30))[0],'turn-large');
assert.equal(codes(arc(3,Math.PI))[0],undefined,'Hairpin 6 m center diameter + 3.5 m width is 9.5 m outside, valid');
assert.equal(codes(arc(2.25,Math.PI))[0],'hairpin');
assert.equal(codes(arc(6,Math.PI/2,3)).length,0,'Three gates cannot establish a sustained circular bend');
const corners=[[0,0],[30,0],[30,40],[0,40]].map(([x,y],i)=>makeGate({x:(20+x)*scale,y:(20+y)*scale},'Center',3.5*scale,i%2?0:Math.PI/2));
assert.ok(!codes([...corners,startGate(corners[0])]).some(c=>c.startsWith('turn-')),'Rectangle gates must not be classified as a constant circle');
const fixed=structuredClone(fixture.gates);
const narrow=fixed.findIndex(g=>!g.kind&&Math.hypot(g.left.x-g.right.x,g.left.y-g.right.y)/scale<3.4);
const center={x:(fixed[narrow].left.x+fixed[narrow].right.x)/2,y:(fixed[narrow].left.y+fixed[narrow].right.y)/2};fixed[narrow]={...makeGate(center,'Center',3.5*scale,Math.PI/2),breakBefore:true};
const row=fixed.filter(g=>g.slalomGroup);row.forEach((g,i)=>{g.left={x:(15+i*10)*scale,y:75*scale};g.right={...g.left};g.slalomWidth=3.5*scale});
assert.ok(!codes(fixed).includes('width'));assert.ok(!codes(fixed).some(c=>c.startsWith('slalom-')),'Fixing a row should clear its flags');
const endurance=courseViolations(fixture.gates,scale,'endurance','hairpin');
assert.ok(endurance.some(i=>i.code==='closed-course'));assert.ok(endurance.some(i=>i.code==='straight'),'82 m also exceeds Endurance hairpin-end limit');
console.log('Nine genuine demo violations; valid turns, hairpin outside diameter, rectangle rejection, transform invariance and flag clearing passed.');

const deleted=deleteGates(fixture.gates,[3]);assert.equal(courseViolations(deleted,scale,'autocross','wide').length,8);assert.equal(deleted[3].breakBefore,true,'Deleting a section start must not invent a connection');
