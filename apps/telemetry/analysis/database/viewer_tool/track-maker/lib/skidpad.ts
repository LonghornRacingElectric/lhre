import {distance,middle,type Gate,type Point} from './geometry.ts';

// Formula SAE 2027 V1 D.10.1, pp.137–138, including the diagram's crossover gaps.
// left/right store the circle centers, never editable individual cone positions.
export const SKIDPAD={centers:18.25,innerRadius:7.625,outerRadius:10.625,pathRadius:9.125,gateOffset:13};
export function makeSkidpad(center:Point,scale:number,angle=0):Gate{
 const half=SKIDPAD.centers*scale/2,dx=Math.cos(angle)*half,dy=Math.sin(angle)*half;
 return {kind:'skidpad',anchor:'Center',breakBefore:true,left:{x:center.x-dx,y:center.y-dy},right:{x:center.x+dx,y:center.y+dy}};
}
export function skidpadTransform(g:Gate){
 const center=middle(g),scale=distance(g.left,g.right)/SKIDPAD.centers,angle=Math.atan2(g.right.y-g.left.y,g.right.x-g.left.x);
 const point=(x:number,y:number):Point=>({x:center.x+scale*(x*Math.cos(angle)-y*Math.sin(angle)),y:center.y+scale*(x*Math.sin(angle)+y*Math.cos(angle))});
 return {center,scale,angle,point};
}
export function skidpadCones(g:Gate){
 const {point}=skidpadTransform(g),cones:{point:Point;group:string}[]=[];
 for(const side of [-1,1]){
  const cx=side*SKIDPAD.centers/2;
  for(let i=0;i<16;i++){
   const a=i*Math.PI/8;
   cones.push({point:point(cx+SKIDPAD.innerRadius*Math.cos(a),SKIDPAD.innerRadius*Math.sin(a)),group:`${side}:inner`});
   // Omit the three crossover-facing outer cones, as in the official diagram.
   if((side===-1?[15,0,1]:[7,8,9]).includes(i))continue;
   cones.push({point:point(cx+SKIDPAD.outerRadius*Math.cos(a),SKIDPAD.outerRadius*Math.sin(a)),group:`${side}:outer`});
  }
 }
 for(const y of [-SKIDPAD.gateOffset,SKIDPAD.gateOffset])for(const x of [-1.5,1.5])cones.push({point:point(x,y),group:y>0?'entry':'exit'});
 return cones;
}
export function skidpadFits(g:Gate,width:number,height:number){
 // Circle extents, gate cones and their marking allowance must fit; never resize.
 const {point}=skidpadTransform(g),points:Point[]=[];
 for(const cx of [-SKIDPAD.centers/2,SKIDPAD.centers/2])for(let i=0;i<128;i++)points.push(point(cx+(SKIDPAD.outerRadius+.15)*Math.cos(i*Math.PI/64),(SKIDPAD.outerRadius+.15)*Math.sin(i*Math.PI/64)));
 points.push(...skidpadCones(g).map(c=>c.point));
 return points.every(p=>p.x>=0&&p.y>=0&&p.x<=width&&p.y<=height);
}
export function skidpadLength(g:Gate,scale:number){
 // Four complete centerline laps plus 13 m entry and 13 m exit, no double-counted cones.
 return (4*2*Math.PI*SKIDPAD.pathRadius+2*SKIDPAD.gateOffset)*skidpadTransform(g).scale/scale;
}
