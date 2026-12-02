import {makeGate,type Gate} from './geometry.ts';
import {makeSlalom} from './slalom.ts';

export function ruleBreakerTrack(scale:number){
 const gates:Gate[]=[];
 function section(next:Gate[]){if(gates.length&&next.length)next[0].breakBefore=true;gates.push(...next)}
 const gate=(x:number,y:number,width:number,angle=0)=>makeGate({x:x*scale,y:y*scale},'Center',width*scale,angle);
 section([gate(8,12,3.5,Math.PI/2),gate(49,12,3.5,Math.PI/2),gate(90,12,3.5,Math.PI/2)]);
 section([gate(12,35,2,Math.PI/2),gate(28,35,3.5,Math.PI/2)]);
 function arc(cx:number,cy:number,radius:number,start:number,sweep:number,steps:number){
  return Array.from({length:steps+1},(_,i)=>{const angle=start+sweep*i/steps;return gate(cx+radius*Math.cos(angle),cy+radius*Math.sin(angle),3.5,angle)});
 }
 section(arc(50,38,6,Math.PI,Math.PI/2,4)); // 12 m constant turn, below both minima.
 section(arc(72,42,2.25,-Math.PI/2,Math.PI,6)); // 8 m outside hairpin, below 9 m.
 section(arc(145,46,30,Math.PI,Math.PI/2,6)); // 60 m constant turn, above both maxima.
 const slalom=makeSlalom({x:15*scale,y:75*scale},0,4,4*scale,2*scale,1,'rule-breaker-slalom');
 const locations=[[15,75],[19,76],[35,75],[39,75]];
 slalom.forEach((g,i)=>{g.left={x:locations[i][0]*scale,y:locations[i][1]*scale};g.right={...g.left}});section(slalom);
 return {lot:'both',name:'rule breaker',notes:'Rule flag demonstration (2027 V1). Intentionally invalid: narrow gate, 82 m straight (over both end-turn limits), 12 m and 60 m constant turns, 8 m outside hairpin, and a bent slalom with short/long gaps and a narrow lane. Separate sections make each violation easy to inspect. Do not lay out or drive this demonstration.',gates,closed:false,scale,eventMode:'autocross',straightEnds:'wide'};
}
