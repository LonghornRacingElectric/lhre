import {boundaryGates,distance,type Gate,type Point} from './geometry.ts';

export function makeSlalom(origin:Point,heading:number,count:number,spacing:number,width:number,firstPass:-1|1,group:string):Gate[]{
 return Array.from({length:count},(_,i)=>{const p={x:origin.x+Math.cos(heading)*spacing*i,y:origin.y+Math.sin(heading)*spacing*i};
  return {kind:'slalom',anchor:'Center',left:p,right:{...p},pass:(i%2?-firstPass:firstPass) as -1|1,slalomGroup:group,slalomHeading:heading,slalomWidth:width};});
}
export function slalomFits(row:Gate[],width:number,height:number){
 return boundaryGates(row,0).every(g=>[g.left,g.right].every(p=>p.x>=0&&p.y>=0&&p.x<=width&&p.y<=height));
}
export function moveSlalom(gates:Gate[],group:string,dx:number,dy:number){
 return gates.map(g=>g.slalomGroup!==group?g:{...g,left:{x:g.left.x+dx,y:g.left.y+dy},right:{x:g.right.x+dx,y:g.right.y+dy}});
}
export function rotateSlalom(gates:Gate[],group:string,angle:number){
 const row=gates.filter(g=>g.slalomGroup===group),a=row[0].left,b=row.at(-1)!.left,center={x:(a.x+b.x)/2,y:(a.y+b.y)/2};
 return gates.map(g=>{if(g.slalomGroup!==group)return g;const dx=g.left.x-center.x,dy=g.left.y-center.y,p={x:center.x+dx*Math.cos(angle)-dy*Math.sin(angle),y:center.y+dx*Math.sin(angle)+dy*Math.cos(angle)};
  return {...g,left:p,right:{...p},slalomHeading:(g.slalomHeading??Math.atan2(b.y-a.y,b.x-a.x))+angle};});
}
export function rowSpacing(row:Gate[],scale:number){return row.length>1?distance(row[0].left,row[1].left)/scale:0}
