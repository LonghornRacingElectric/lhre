import {normalizeLoop,type Gate,type Point,type Track} from './geometry.ts';
import {skidpadFits} from './skidpad.ts';

// Native image crop origins within pickle-both-lots-aligned.png. Footer pixels
// are excluded from map height. Every view uses the same pixel scale.
export const lotFrames:Record<string,{site:string;x:number;y:number;width:number;height:number}>={
 'cota-e':{site:'cota',x:0,y:0,width:3780,height:2310},
 both:{site:'pickle',x:0,y:0,width:3286,height:1714},
 left:{site:'pickle',x:0,y:68,width:1610,height:1646},
 right:{site:'pickle',x:1825,y:84,width:1461,height:1371},
};
export function inLot(p:Point,lot:string){const r=lotFrames[lot];return !!r&&p.x>=0&&p.y>=0&&p.x<=r.width&&p.y<=r.height}
export function projectReference(track:Track,target:string){
 const source=lotFrames[track.lot],dest=lotFrames[target];
 if(!source||!dest||source.site!==dest.site)return {gates:[] as Gate[],placed:[] as Gate[],cropped:true};
 const move=(p:Point)=>({...p,x:p.x+source.x-dest.x,y:p.y+source.y-dest.y});
 const gates=normalizeLoop(track.gates,track.closed).map(g=>({...g,left:move(g.left),right:move(g.right)}));
 const retained=gates.map((g,i)=>({g,i})).filter(({g})=>g.kind==='skidpad'?skidpadFits(g,dest.width,dest.height):inLot(g.left,target)||inLot(g.right,target));
 const cropped=retained.length!==gates.length||gates.some(g=>!inLot(g.left,target)||!inLot(g.right,target));
 const unlink=(p:Point)=>p.landmark?.startsWith('start:')?{x:p.x,y:p.y}:p;
 const placed=retained.map(({g,i},index)=>({...g,
  left:cropped?unlink(g.left):g.left,right:cropped?unlink(g.right):g.right,
  breakBefore:index>0&&(!!g.breakBefore||i!==retained[index-1].i+1),
 }));
 return {gates,placed,cropped};
}

export function gateRuns(gates:Gate[]){const runs:Gate[][]=[];let split=true;for(const gate of gates){if(gate.kind==='skidpad'){split=true;continue}if(split||gate.breakBefore){runs.push([]);split=false}runs[runs.length-1].push(gate)}return runs}

// Appended start aliases must never attach a source loop to the destination's
// start cones. Source coordinates and existing destination geometry are retained.
export function appendReference(current:Gate[],reference:Gate[]){
 const groups=new Map<string,string>();
 const unlink=(p:Point)=>p.landmark?.startsWith('start:')?{x:p.x,y:p.y}:p;
 for(const g of reference)if(g.slalomGroup&&!groups.has(g.slalomGroup))groups.set(g.slalomGroup,crypto.randomUUID());
 return [...current,...reference.map((g,i)=>({...g,slalomGroup:g.slalomGroup?groups.get(g.slalomGroup):undefined,left:unlink(g.left),right:unlink(g.right),breakBefore:i===0&&current.length>0?true:g.breakBefore}))];
}
