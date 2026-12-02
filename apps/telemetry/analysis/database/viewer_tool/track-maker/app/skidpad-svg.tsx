import {SKIDPAD,skidpadCones,skidpadTransform} from '../lib/skidpad';
import type {Gate} from '../lib/geometry';

export default function SkidpadSvg({gate,color,unit,mini=false}:{gate:Gate;color:string;unit:number;mini?:boolean}){
 const {center,scale,angle}=skidpadTransform(gate),r=SKIDPAD.pathRadius;
 return <g>
  <g transform={`translate(${center.x} ${center.y}) rotate(${angle*180/Math.PI}) scale(${scale})`} fill="none" stroke={color} strokeWidth={(mini?.6:1)*unit/scale}>
   {[-1,1].map(side=><g key={side}>
    <circle cx={side*r} cy={0} r={SKIDPAD.innerRadius-.08}/>
    <path d={side===-1?`M${-r+(SKIDPAD.outerRadius+.08)/Math.sqrt(2)},${(SKIDPAD.outerRadius+.08)/Math.sqrt(2)} A${SKIDPAD.outerRadius+.08},${SKIDPAD.outerRadius+.08} 0 1 1 ${-r+(SKIDPAD.outerRadius+.08)/Math.sqrt(2)},${-(SKIDPAD.outerRadius+.08)/Math.sqrt(2)}`:`M${r-(SKIDPAD.outerRadius+.08)/Math.sqrt(2)},${-(SKIDPAD.outerRadius+.08)/Math.sqrt(2)} A${SKIDPAD.outerRadius+.08},${SKIDPAD.outerRadius+.08} 0 1 1 ${r-(SKIDPAD.outerRadius+.08)/Math.sqrt(2)},${(SKIDPAD.outerRadius+.08)/Math.sqrt(2)}`}/>
   </g>)}
   {!mini&&<>
    <path d={`M0,13 L0,0 A${r},${r} 0 1 1 ${2*r},0 A${r},${r} 0 1 1 0,0 A${r},${r} 0 1 0 ${-2*r},0 A${r},${r} 0 1 0 0,0 L0,-13`} strokeDasharray=".5 .35" opacity=".7"/>
    <path d="M-1.5,-13 V-7.5 M1.5,-13 V-7.5 M-1.5,13 V7.5 M1.5,13 V7.5"/>
    <path d="M-9.125,0 H9.125" strokeDasharray=".2 .2"/>
    <g fill={color} stroke="#301833" strokeWidth={.2} paintOrder="stroke" fontSize={Math.max(1.2,8*unit/scale)} textAnchor="middle">
     <text x={-r} y="-.6">LAPS 3 &amp; 4</text><text x={r} y="-.6">LAPS 1 &amp; 2</text>
     <text x="0" y="15">ENTRY ↑</text><text x="0" y="-14">EXIT ↑</text>
     <text x={-r} y={-r}>←</text><text x={r} y={-r}>→</text>
    </g>
   </>}
  </g>
  {skidpadCones(gate).map((c,i)=><circle key={i} cx={c.point.x} cy={c.point.y} r={(mini?1.5:3.5)*unit} fill={color} stroke="#fff" strokeWidth={.7*unit}/>)}
 </g>;
}
