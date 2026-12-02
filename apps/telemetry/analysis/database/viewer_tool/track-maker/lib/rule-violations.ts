import {distance,isLoop,middle,type EventMode,type Gate,type Point} from './geometry.ts';
import {eventRules,slalomRows} from './event-rules.ts';

export type RuleIssue={id:string;code:string;label:string;detail:string;point:Point;points:Point[];indices:number[]};
type Node={gate:Gate;point:Point;index:number};
function normalRuns(gates:Gate[]){
 const runs:Node[][]=[];let run:Node[]=[];
 const flush=()=>{if(run.length)runs.push(run);run=[]};
 gates.forEach((gate,index)=>{if(gate.kind||gate.breakBefore)flush();if(!gate.kind)run.push({gate,point:middle(gate),index})});flush();return runs;
}
export function fittedCircle(a:Point,b:Point,c:Point){
 // Work relative to a to avoid cancellation at large map coordinates.
 const bx=b.x-a.x,by=b.y-a.y,cx=c.x-a.x,cy=c.y-a.y,d=2*(bx*cy-by*cx);
 if(Math.abs(d)<1e-8)return null;
 const bb=bx*bx+by*by,cc=cx*cx+cy*cy,center={x:a.x+(cy*bb-by*cc)/d,y:a.y+(bx*cc-cx*bb)/d};
 return {center,radius:distance(center,a),sign:Math.sign(d)};
}
function straightRuns(nodes:Node[]){
 const runs:Node[][]=[];let run:Node[]=[],axis:Point|null=null;
 for(let i=1;i<nodes.length;i++){
  const a=nodes[i-1],b=nodes[i],dx=b.point.x-a.point.x,dy=b.point.y-a.point.y,len=Math.hypot(dx,dy);if(len<.001)continue;
  const dir={x:dx/len,y:dy/len};
  if(axis&&dir.x*axis.x+dir.y*axis.y>=Math.cos(5*Math.PI/180))run.push(b);
  else{if(run.length>1)runs.push(run);run=[a,b];axis=dir}
 }
 if(run.length>1)runs.push(run);return runs;
}
function circularRuns(nodes:Node[],scale:number){
 const arcs:{nodes:Node[];center:Point;radius:number;sweep:number}[]=[];
 let samples:{i:number;center:Point;radius:number;sign:number}[]=[];
 function flush(){
  // Four or more gates with mutually consistent circle fits distinguish a
  // sustained circular bend from one arbitrary corner or a changing-radius turn.
  if(samples.length>=2){
   const first=samples[0],last=samples.at(-1)!,arcNodes=nodes.slice(first.i-1,last.i+2);
   const center={x:samples.reduce((n,s)=>n+s.center.x,0)/samples.length,y:samples.reduce((n,s)=>n+s.center.y,0)/samples.length};
   const radius=samples.reduce((n,s)=>n+s.radius,0)/samples.length;
   const residual=Math.max(...arcNodes.map(n=>Math.abs(distance(n.point,center)-radius)));
   // Points on a rectangle are also concyclic. The gate cross-sections must
   // agree with the fitted radial direction, rather than treating every such
   // polygon as a circular course. Allow coarse gate placement on real arcs.
   const radial=arcNodes.filter(n=>{const dx=n.gate.right.x-n.gate.left.x,dy=n.gate.right.y-n.gate.left.y,rx=n.point.x-center.x,ry=n.point.y-center.y,den=Math.hypot(dx,dy)*Math.hypot(rx,ry);return den>0&&Math.abs((dx*rx+dy*ry)/den)>=Math.cos(25*Math.PI/180)}).length/arcNodes.length;
   let sweep=0;for(let j=1;j<arcNodes.length;j++){const a=arcNodes[j-1].point,b=arcNodes[j].point,ax=a.x-center.x,ay=a.y-center.y,bx=b.x-center.x,by=b.y-center.y;sweep+=Math.abs(Math.atan2(ax*by-ay*bx,ax*bx+ay*by))}
   if(radial>=.75&&residual<=Math.max(.02*scale,radius*.03)&&sweep>=Math.PI/6)arcs.push({nodes:arcNodes,center,radius,sweep});
  }
  samples=[];
 }
 for(let i=1;i<nodes.length-1;i++){
  const circle=fittedCircle(nodes[i-1].point,nodes[i].point,nodes[i+1].point);
  if(!circle||circle.radius<.1*scale){flush();continue}
  const prev=samples.at(-1);
  if(prev&&(prev.i!==i-1||circle.sign!==prev.sign||Math.abs(circle.radius-prev.radius)>prev.radius*.03||distance(circle.center,prev.center)>prev.radius*.03))flush();
  samples.push({i,...circle});
 }
 flush();return arcs;
}
export function courseViolations(gates:Gate[],scale:number,mode:EventMode,ends:'wide'|'hairpin'='wide'):RuleIssue[]{
 const rules=eventRules(mode);if(!rules||!Number.isFinite(scale)||scale<=0)return [];
 const issues:RuleIssue[]=[];
 const add=(code:string,label:string,detail:string,indices:number[],points?:Point[],point?:Point)=>{
  const ids=[...new Set(indices)].sort((a,b)=>a-b),path=points||ids.map(i=>middle(gates[i]));
  const id=`${code}:${ids.join(',')}`;if(issues.some(i=>i.id===id))return;
  issues.push({id,code,label,detail,indices:ids,points:path,point:point||path[Math.floor(path.length/2)]});
 };
 gates.forEach((g,i)=>{if(!g.kind){const width=distance(g.left,g.right)/scale;if(width<rules.width-.001)add('width','Gate too narrow',`${width.toFixed(2)} m wide; minimum ${rules.width} m.`,[i],[g.left,g.right],middle(g))}});
 for(const nodes of normalRuns(gates)){
  const cyclic=isLoop(gates)?[...nodes,...nodes.slice(1)]:nodes;
  const max=ends==='wide'?rules.straightWide:rules.straightHairpin;
  for(const run of straightRuns(cyclic)){
   const length=run.slice(1).reduce((sum,n,i)=>sum+distance(run[i].point,n.point),0)/scale;
   if(length>max+.001)add('straight','Straight too long',`≈ ${length.toFixed(1)} m; maximum ${max} m with ${ends==='wide'?'wide turns':'hairpins'} at the ends.`,run.map(n=>n.index),run.map(n=>n.point),{x:(run[0].point.x+run.at(-1)!.point.x)/2,y:(run[0].point.y+run.at(-1)!.point.y)/2});
  }
  for(const arc of circularRuns(cyclic,scale)){
   const diameter=2*arc.radius/scale,indices=arc.nodes.map(n=>n.index),points=arc.nodes.map(n=>n.point);
   const hairpin=arc.sweep>=3*Math.PI/4&&arc.sweep<=5*Math.PI/4;
   if(hairpin){
    const outside=diameter+Math.max(...arc.nodes.map(n=>distance(n.gate.left,n.gate.right)/scale));
    if(outside<rules.hairpinMin-.02)add('hairpin','Hairpin too tight',`Estimated outside diameter ${outside.toFixed(2)} m; minimum ${rules.hairpinMin} m.`,indices,points);
   }else if(diameter<rules.turnMin-.02||diameter>rules.turnMax+.02){
    add(diameter<rules.turnMin?'turn-small':'turn-large',diameter<rules.turnMin?'Constant turn too tight':'Constant turn too wide',`Estimated diameter ${diameter.toFixed(2)} m; allowed ${rules.turnMin}–${rules.turnMax} m.`,indices,points);
   }
  }
 }
 for(const row of slalomRows(gates)){
  const indices=row.map(g=>gates.indexOf(g)),a=row[0].left,b=row.at(-1)!.left,span=distance(a,b);
  const gaps=row.slice(1).map((g,i)=>({length:distance(row[i].left,g.left)/scale,i}));
  for(const [code,label,invalid,bound] of [
   ['slalom-close','Slalom cones too close',gaps.filter(g=>g.length<rules.slalomMin-.001),`minimum ${rules.slalomMin} m`],
   ['slalom-wide','Slalom cones too far apart',gaps.filter(g=>g.length>rules.slalomMax+.001),`maximum ${rules.slalomMax} m`],
  ] as const){
   if(invalid.length){const gap=invalid[0];add(code,label,`${gap.length.toFixed(2)} m gap; ${bound}.`,[indices[gap.i],indices[gap.i+1]],[row[gap.i].left,row[gap.i+1].left]);}
  }
  if(row.length<2)add('slalom-count','Incomplete slalom','A slalom needs successive cones to establish spacing.',indices,[a]);
  const offsets=row.map(g=>span?Math.abs((b.x-a.x)*(a.y-g.left.y)-(a.x-g.left.x)*(b.y-a.y))/span/scale:0),offset=Math.max(...offsets);
  if(offset>.02)add('slalom-line','Slalom is not straight',`Cone row departs ${offset.toFixed(2)} m from its straight axis.`,indices,row.map(g=>g.left),row[offsets.indexOf(offset)].left);
  const narrow=row.find(g=>g.slalomWidth!==undefined&&g.slalomWidth/scale<rules.width-.001);
  if(narrow)add('slalom-width','Slalom lane too narrow',`${(narrow.slalomWidth!/scale).toFixed(2)} m lane; minimum ${rules.width} m.`,indices,[narrow.left]);
 }
 if(mode==='endurance'&&gates.length>1&&!isLoop(gates))add('closed-course','Endurance course is not closed','Endurance needs a single closed circuit before laps to 22 km can be calculated.',[0],[middle(gates[0])]);
 // A straight crossing the start line may be measured both as a partial and a
 // complete run. Keep the full run's flag, rather than flagging the same feature twice.
 return issues.filter((issue,i)=>issue.code!=='straight'||!issues.some((other,j)=>i!==j&&other.code==='straight'&&other.indices.length>issue.indices.length&&issue.indices.every(n=>other.indices.includes(n))));
}
