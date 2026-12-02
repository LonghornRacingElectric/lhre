import type {RuleIssue} from '../lib/rule-violations';

export default function RuleFlagsSvg({issues,unit,width,height,activeId,onSelect}:{issues:RuleIssue[];unit:number;width:number;height:number;activeId:string|null;onSelect:(id:string)=>void}){
 const placed:{x:number;y:number}[]=[];
 return <g className="rule-flags">
  {issues.map((issue,index)=>{
   const active=issue.id===activeId;
   let marker={x:issue.point.x+12*unit,y:issue.point.y-12*unit};
   for(let attempt=0;attempt<32;attempt++){
    const angle=attempt*Math.PI/4,radius=attempt?Math.ceil(attempt/8)*36*unit:0;
    marker={x:Math.max(6*unit,Math.min(width-32*unit,issue.point.x+12*unit+Math.cos(angle)*radius)),y:Math.max(26*unit,Math.min(height-12*unit,issue.point.y-12*unit+Math.sin(angle)*radius))};
    if(placed.every(p=>Math.hypot(p.x-marker.x,p.y-marker.y)>32*unit))break;
   }
   placed.push(marker);
   const d=issue.points.map((p,i)=>`${i?'L':'M'}${p.x},${p.y}`).join(' ');
   return <g key={issue.id}>
    <g pointerEvents="none">
     {issue.points.length>1&&<><path d={d} fill="none" stroke="#301833" strokeWidth={(active?6:4)*unit}/><path d={d} fill="none" stroke="#ff2b2b" strokeWidth={(active?3:2)*unit} strokeDasharray={active?undefined:`${5*unit} ${3*unit}`}/></>}
     <circle cx={issue.point.x} cy={issue.point.y} r={6*unit} fill="none" stroke="#ff2b2b" strokeWidth={2*unit}/>
     <line x1={issue.point.x} y1={issue.point.y} x2={marker.x} y2={marker.y} stroke="#ff2b2b" strokeWidth={unit}/>
    </g>
    <g transform={`translate(${marker.x} ${marker.y})`} role="button" tabIndex={0} aria-label={`Rule flag ${index+1}: ${issue.label}`} data-rule-id={issue.id} className="rule-flag-marker" onPointerDown={e=>e.stopPropagation()} onClick={e=>{e.stopPropagation();onSelect(issue.id)}} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();e.stopPropagation();onSelect(issue.id)}}}>
     <title>{issue.label}: {issue.detail}</title>
     <path d={`M0,${8*unit} V${-20*unit}`} stroke="#fff" strokeWidth={2*unit}/>
     <path d={`M0,${-20*unit} H${25*unit} L${20*unit},${-11*unit} L${25*unit},${-2*unit} H0 Z`} fill={active?'#d5006d':'#960018'} stroke="#fff" strokeWidth={1.2*unit}/>
     <text x={10*unit} y={-7*unit} fill="#fff" fontWeight="800" fontSize={11*unit} textAnchor="middle" pointerEvents="none">{index+1}</text>
    </g>
   </g>;
  })}
 </g>;
}
