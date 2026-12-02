export type Point={x:number;y:number; landmark?:string};
export type EventMode='free'|'autocross'|'endurance';
export type Gate={left:Point;right:Point;anchor:'Left'|'Center'|'Right';kind?:'slalom'|'skidpad';pass?:-1|1;breakBefore?:boolean;driversChoice?:boolean;slalomGroup?:string;slalomHeading?:number;slalomWidth?:number};
export type Track={baseCamp?:Point[]|null;id:string;lot:string;name:string;notes:string;gates:Gate[];closed:boolean;scale:number;createdAt:string;updatedAt:string;revision:number;eventMode?:EventMode;straightEnds?:'wide'|'hairpin'};
export const distance=(a:Point,b:Point)=>Math.hypot(a.x-b.x,a.y-b.y);
export const middle=(g:Gate)=>({x:(g.left.x+g.right.x)/2,y:(g.left.y+g.right.y)/2});
export function moveGateTo(g:Gate,side:'left'|'right',target:Point,independent:boolean):Gate{
 if(independent&&g.kind!=='slalom')return {...g,[side]:target};
 const dx=target.x-g[side].x,dy=target.y-g[side].y;
 return {...g,left:{x:g.left.x+dx,y:g.left.y+dy},right:{x:g.right.x+dx,y:g.right.y+dy},[side]:target};
}
export function makeGate(p:Point,mode:Gate['anchor'],width:number,angle:number):Gate{
 const v={x:Math.cos(angle)*width,y:Math.sin(angle)*width};
 return {anchor:mode,left:mode==='Left'?{...p}:{x:p.x-v.x*(mode==='Center'?.5:1),y:p.y-v.y*(mode==='Center'?.5:1)},right:mode==='Right'?{...p}:{x:p.x+v.x*(mode==='Center'?.5:1),y:p.y+v.y*(mode==='Center'?.5:1)}};
}
export function nearest(p:Point,landmarks:Point[],radius:number){let best:Point|undefined;let d=radius;for(const q of landmarks){const n=distance(p,q);if(n<d){best=q;d=n}}return best;}
export function snapGate(g:Gate,marks:Point[],radius:number,mode:Gate['anchor']):Gate{
 const l=nearest(g.left,marks,radius),r=nearest(g.right,marks,radius);
 if(l&&r&&distance(l,r)>1&&Math.abs(distance(l,r)-distance(g.left,g.right))<1)return {...g,left:{...l},right:{...r}};
 const useLeft=mode==='Left'||(mode==='Center'&&!!l&&(!r||distance(l,g.left)<distance(r,g.right)));
 const a=useLeft?l:r;if(!a)return g;const b=useLeft?g.left:g.right;const dx=a.x-b.x,dy=a.y-b.y;
 return {...g,left:useLeft?{...a}:{x:g.left.x+dx,y:g.left.y+dy},right:useLeft?{x:g.right.x+dx,y:g.right.y+dy}:{...a}};
}

export function sameGate(a:Gate,b:Gate,tolerance=.01){return distance(a.left,b.left)<tolerance&&distance(a.right,b.right)<tolerance}
export function isLoop(gs:Gate[]){return gs.length>2&&!gs.some(g=>g.breakBefore||g.kind==='skidpad')&&gs[0].kind!=='slalom'&&sameGate(gs[0],gs[gs.length-1])}
export function startGate(g:Gate):Gate{return {anchor:g.anchor,left:{...g.left,landmark:'start:left'},right:{...g.right,landmark:'start:right'}}}
export function normalizeLoop(gs:Gate[],closed:boolean){return closed&&!gs.some(g=>g.breakBefore)&&gs.length>1&&!isLoop(gs)?[...gs,startGate(gs[0])]:gs}
export function followStart(gs:Gate[]):Gate[]{if(!gs.length)return gs;const resolve=(p:Point):Point=>p.landmark==='start:left'?{...gs[0].left,landmark:p.landmark}:p.landmark==='start:right'?{...gs[0].right,landmark:p.landmark}:p;return gs.map((g,i)=>i===0?g:{...g,left:resolve(g.left),right:resolve(g.right)})}
export function deleteGates(gates:Gate[],indices:number[]){
 const removed=new Set(indices),next:Gate[]=[];let carryBreak=false;
 const unlink=(p:Point)=>removed.has(0)&&p.landmark?.startsWith('start:')?{x:p.x,y:p.y}:p;
 gates.forEach((g,i)=>{if(removed.has(i)){carryBreak=carryBreak||!!g.breakBefore;return}next.push({...g,breakBefore:g.breakBefore||carryBreak,left:unlink(g.left),right:unlink(g.right)});carryBreak=false});
 return next;
}
// Interpolating cubic segments pass through each cone. Short adjacent segments limit handles.
export function outlinePath(points:Point[],curved:boolean,closed=false):string{
 const ps=closed&&points.length>2&&distance(points[0],points[points.length-1])<.01?points.slice(0,-1):points;
 if(!ps.length)return '';const xy=(p:Point)=>`${p.x},${p.y}`;
 let d=`M${xy(ps[0])}`;if(ps.length===1)return d;
 const count=closed?ps.length:ps.length-1;
 for(let i=0;i<count;i++){
  const a=ps[i],b=ps[(i+1)%ps.length];
  if(!curved||ps.length<3){d+=` L${xy(b)}`;continue}
  const prev=ps[i===0?(closed?ps.length-1:0):i-1],next=ps[(i+2)%ps.length]||b;
  const after=!closed&&i===ps.length-2?b:next;
  const len=distance(a,b),h1=Math.min(len,distance(prev,a)||len)/3,h2=Math.min(len,distance(b,after)||len)/3;
  const t1=distance(prev,b)||1,t2=distance(a,after)||1;
  const c1={x:a.x+(b.x-prev.x)/t1*h1,y:a.y+(b.y-prev.y)/t1*h1};
  const c2={x:b.x-(after.x-a.x)/t2*h2,y:b.y-(after.y-a.y)/t2*h2};
  d+=` C${xy(c1)} ${xy(c2)} ${xy(b)}`;
 }
 return d+(closed?' Z':'');
}

// Slalom cones belong to one boundary. The indicated passing side contains
// the corridor; the opposite edge is inferred without adding a physical cone.
export function boundaryGates(gates:Gate[],fallbackWidth:number):Gate[]{
 return gates.map((gate,index)=>{
  if(gate.kind!=='slalom')return gate;
  const before=gates.slice(0,index).reverse().find(g=>g.kind!=='slalom');
  const after=gates.slice(index+1).find(g=>g.kind!=='slalom');
  const widths=[before,after].filter((g):g is Gate=>!!g).map(g=>distance(g.left,g.right)).filter(w=>w>0);
  const width=gate.slalomWidth??(widths.length?widths.reduce((sum,w)=>sum+w,0)/widths.length:fallbackWidth);
  const cone=gate.left;
  const normal=gate.slalomHeading===undefined?{x:1,y:0}:{x:-Math.sin(gate.slalomHeading),y:Math.cos(gate.slalomHeading)};
  return (gate.pass||1)===1
   ?{...gate,left:cone,right:{x:cone.x+normal.x*width,y:cone.y+normal.y*width}}
   :{...gate,left:{x:cone.x-normal.x*width,y:cone.y-normal.y*width},right:cone};
 });
}


// Keep the stored cone identities intact while connecting the physical edges.
export function connectGate(previous: Gate, next: Gate): Gate {
 const turn = (a: Point, b: Point, c: Point) =>
  (b.x-a.x)*(c.y-a.y) - (b.y-a.y)*(c.x-a.x);
 const a=previous.left, b=next.left, c=previous.right, d=next.right;
 const crosses=turn(a,b,c)*turn(a,b,d)<0 && turn(c,d,a)*turn(c,d,b)<0;
 return crosses ? {...next,left:next.right,right:next.left} : next;
}

export function visibleGateRuns(gates: Gate[]): Gate[][] {
 const runs: Gate[][]=[];
 let current: Gate[]=[];
 for(const gate of gates){
  if(gate.kind || gate.breakBefore) current=[];
  if(gate.kind) continue;
  if(!current.length) runs.push(current);
  current.push(current.length ? connectGate(current[current.length-1],gate) : gate);
 }
 return runs;
}
