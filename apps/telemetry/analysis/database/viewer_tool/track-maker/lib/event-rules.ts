import {distance,isLoop,middle,type EventMode,type Gate,type Point} from './geometry.ts';
import {trackLength} from './track-length.ts';

// Formula SAE 2027 V1 D.11.1 and D.12.2. Speed, autocross run length,
// and passing-zone requirements are intentionally omitted from editor presets.
export const EVENT_RULES={
 autocross:{name:'Autocross',width:3.5,slalomMin:7.62,slalomMax:12.19,slalomDefault:10,straightWide:45,straightHairpin:60,turnMin:23,turnMax:45,hairpinMin:9,section:'D.11.1'},
 endurance:{name:'Endurance',width:4.5,slalomMin:9,slalomMax:15,slalomDefault:12,straightWide:61,straightHairpin:77,turnMin:30,turnMax:54,hairpinMin:9,section:'D.12.2'},
} as const;
export function eventRules(mode:EventMode){return mode==='free'?null:EVENT_RULES[mode]}
export function enduranceLaps(gates:Gate[],scale:number){
 if(!isLoop(gates)||gates.some(g=>g.kind==='skidpad'))return null;
 const length=trackLength(gates,scale);if(length<.01)return null;
 const laps=Math.ceil(22000/length);return {laps,lapLength:length,total: laps*length,exact:22000/length};
}
export function slalomRows(gates:Gate[]){
 const rows:Gate[][]=[];const byId=new Map<string,Gate[]>();let legacy:Gate[]|null=null;
 for(const g of gates){
  if(g.kind!=='slalom'){legacy=null;continue}
  if(g.slalomGroup){legacy=null;let row=byId.get(g.slalomGroup);if(!row){row=[];byId.set(g.slalomGroup,row);rows.push(row)}row.push(g)}
  else{if(!legacy||g.breakBefore){legacy=[];rows.push(legacy)}legacy.push(g)}
 }
 return rows;
}
export function courseChecks(gates:Gate[],scale:number,mode:EventMode,ends:'wide'|'hairpin'){
 const rules=eventRules(mode);if(!rules)return [];
 const results:{label:string;ok:boolean;detail:string}[]=[];
 const widths=gates.filter(g=>!g.kind).map(g=>distance(g.left,g.right)/scale);
 if(widths.length){const min=Math.min(...widths);results.push({label:'Gate widths',ok:min>=rules.width-.001,detail:`Smallest ${min.toFixed(2)} m · minimum ${rules.width} m`})}
 for(const [i,row] of slalomRows(gates).entries()){
  const spacings=row.slice(1).map((g,j)=>distance(row[j].left,g.left)/scale),a=row[0].left,b=row.at(-1)!.left,span=distance(a,b);
  const offset=span?Math.max(...row.map(g=>Math.abs((b.x-a.x)*(a.y-g.left.y)-(a.x-g.left.x)*(b.y-a.y))/span/scale)):0;
  const okay=spacings.length>0&&spacings.every(d=>d>=rules.slalomMin-.001&&d<=rules.slalomMax+.001)&&offset<=.02;
  const widthOk=row.every(g=>g.slalomWidth===undefined||g.slalomWidth/scale>=rules.width-.001);
  results.push({label:`Slalom ${i+1}`,ok:okay&&widthOk,detail:`${spacings.length?`${Math.min(...spacings).toFixed(2)}–${Math.max(...spacings).toFixed(2)} m gaps`:'Needs another cone'} · ${offset<=.02?'straight row':'not straight'}${widthOk?'':' · lane too narrow'}`});
 }
 // Combine collinear gate-center segments; checking individual gaps would miss
 // an overlong straight subdivided by several gates. 5 degrees is a display tolerance.
 let longest=0,current=0,axis:Point|null=null,previous:Point|null=null;
 const straightGates=isLoop(gates)?[...gates,...gates.slice(1)]:gates;
 const centers=straightGates.map(g=>({g,p:middle(g)}));
 for(const {g,p} of centers){
  if(g.kind||g.breakBefore){longest=Math.max(longest,current);current=0;axis=null;previous=g.kind?null:p;continue}
  if(previous){const d=distance(previous,p)/scale,v={x:p.x-previous.x,y:p.y-previous.y},mag=Math.hypot(v.x,v.y);
   if(mag){const n={x:v.x/mag,y:v.y/mag};if(axis&&axis.x*n.x+axis.y*n.y>=Math.cos(5*Math.PI/180))current+=d;else{longest=Math.max(longest,current);current=d;axis=n}}}
  previous=p;
 }
 longest=Math.max(longest,current);const max=ends==='wide'?rules.straightWide:rules.straightHairpin;
 if(longest>0)results.push({label:'Straight runs',ok:longest<=max+.001,detail:`Longest ≈ ${longest.toFixed(1)} m · ${max} m limit (${ends==='wide'?'wide turns':'hairpin ends'})`});
 return results;
}
