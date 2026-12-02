import {boundaryGates,distance,middle,type Point,type Gate} from './geometry.ts';
import {skidpadLength} from './skidpad.ts';

// Measure the interpolated gate-center path with the same limited cubic handles
// as outlinePath. Disconnected sections never get an invented connecting segment.
export function centerPathLength(ps:Point[]):number{
 const closed=ps.length>2&&distance(ps[0],ps[ps.length-1])<.01;
 if(closed)ps=ps.slice(0,-1);
 let total=0;
 for(let i=0;i<(closed?ps.length:ps.length-1);i++){
  const a=ps[i],b=ps[(i+1)%ps.length],prev=ps[i-1]||(closed?ps[ps.length-1]:a),after=ps[i+2]||(closed?ps[(i+2)%ps.length]:b),len=distance(a,b);
  if(ps.length<3){total+=len;continue}
  const h1=Math.min(len,distance(prev,a)||len)/3,h2=Math.min(len,distance(b,after)||len)/3;
  const t1=distance(prev,b)||1,t2=distance(a,after)||1;
  const c1={x:a.x+(b.x-prev.x)/t1*h1,y:a.y+(b.y-prev.y)/t1*h1},c2={x:b.x-(after.x-a.x)/t2*h2,y:b.y-(after.y-a.y)/t2*h2};
  let last=a;
  for(let j=1;j<=64;j++){
   const t=j/64,u=1-t,p={x:u*u*u*a.x+3*u*u*t*c1.x+3*u*t*t*c2.x+t*t*t*b.x,y:u*u*u*a.y+3*u*u*t*c1.y+3*u*t*t*c2.y+t*t*t*b.y};
   total+=distance(last,p);last=p;
  }
 }
 return total;
}
export function trackLength(gates:Gate[],scale:number){
 if(!Number.isFinite(scale)||scale<=0)return 0;
 let total=0,run:Gate[]=[];
 const flush=()=>{total+=centerPathLength(boundaryGates(run,3.5052*scale).map(middle))/scale;run=[]};
 for(const g of gates){if(g.breakBefore||g.kind==='skidpad')flush();if(g.kind==='skidpad')total+=skidpadLength(g,scale);else run.push(g)}
 flush();return total;
}
