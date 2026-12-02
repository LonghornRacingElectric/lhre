'use client';
import {useEffect,useRef,useState} from 'react';

// Let users type intermediate values such as "1" on the way to "12.19".
// Commit in-range values live; clamp an unfinished value when focus leaves.
export default function MeasurementInput({value,min,max,step=1,label,onChange,integer=false}:{value:number;min:number;max?:number;step?:number;label:string;onChange:(value:number)=>void;integer?:boolean}){
 const [draft,setDraft]=useState(String(value)),input=useRef<HTMLInputElement>(null);
 useEffect(()=>{if(document.activeElement!==input.current)setDraft(String(value))},[value]);
 function commit(){let n=Number(draft);if(!Number.isFinite(n)||draft==='')n=min;if(integer)n=Math.round(n);n=Math.max(min,Math.min(max??Infinity,n));setDraft(String(n));onChange(n)}
 return <input ref={input} aria-label={label} type="number" min={min} max={max} step={step} value={draft} onChange={e=>{setDraft(e.target.value);const n=Number(e.target.value);if(e.target.value!==''&&Number.isFinite(n)&&n>=min&&n<=(max??Infinity)&&(!integer||Number.isInteger(n)))onChange(n)}} onBlur={commit} onKeyDown={e=>{if(e.key==='Enter')e.currentTarget.blur()}}/>;
}
