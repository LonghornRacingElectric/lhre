import {getDb} from '../../../db';
import {tracks} from '../../../db/schema';
import {eq,and} from 'drizzle-orm';
import {lots} from '../../../lib/lots';
import {inLot} from '../../../lib/references';
import {distance} from '../../../lib/geometry';
import {skidpadFits,SKIDPAD} from '../../../lib/skidpad';
export async function GET(){try{const rows=await getDb().select().from(tracks);return Response.json(rows.map(r=>({...r,gates:JSON.parse(r.gates),closed:!!r.closed})),{headers:{'Cache-Control':'no-store'}})}catch{return Response.json({error:'The shared library is unavailable. Please try again.'},{status:503})}}
export async function POST(req:Request){
 try{
 if(req.headers.get('origin')&&req.headers.get('origin')!==new URL(req.url).origin)return Response.json({error:'Invalid origin'},{status:403});
 const raw=await req.text();if(raw.length>1000000)return Response.json({error:'Track is too large'},{status:413});
 const t=JSON.parse(raw);if(!lots.some(l=>l.id===t.lot)||typeof t.name!=='string'||!t.name.trim()||t.name.length>150||typeof t.notes!=='string'||t.notes.length>20000||!Array.isArray(t.gates)||!t.gates.length||(t.gates.length<2&&t.gates[0]?.kind!=='skidpad')||t.gates.length>1500||!Number.isFinite(t.scale)||t.scale<1||t.scale>200||t.gates.some((g:any)=>!g||!['Left','Center','Right'].includes(g.anchor)||(g.kind!==undefined&&!['slalom','skidpad'].includes(g.kind))||[g.left,g.right].some(p=>!p||!Number.isFinite(p.x)||!Number.isFinite(p.y)||Math.abs(p.x)>5000||Math.abs(p.y)>3500)))return Response.json({error:'Please provide a name and at least two valid gates or a skidpad.'},{status:400});
 if((t.eventMode!==undefined&&!['free','autocross','endurance'].includes(t.eventMode))||(t.straightEnds!==undefined&&!['wide','hairpin'].includes(t.straightEnds))||t.gates.some((g:any)=>(g.slalomGroup!==undefined&&(typeof g.slalomGroup!=='string'||g.slalomGroup.length>100))||(g.slalomHeading!==undefined&&!Number.isFinite(g.slalomHeading))||(g.slalomWidth!==undefined&&(!Number.isFinite(g.slalomWidth)||g.slalomWidth<=0||g.slalomWidth>5000))))return Response.json({error:'Invalid event or slalom settings.'},{status:400});
 const lot=lots.find(l=>l.id===t.lot)!;
 if(t.gates.some((g:any)=>g.kind==='skidpad'&&(Math.abs(distance(g.left,g.right)/t.scale-SKIDPAD.centers)>.001||!skidpadFits(g,lot.width,lot.mapHeight))))return Response.json({error:'The full-size skidpad must fit inside the lot view and keep its 18.25 m center spacing.'},{status:400});
 if(t.gates.some((g:any)=>!inLot(g.left,t.lot)&&!inLot(g.right,t.lot)))return Response.json({error:'Each gate must have at least one cone inside the selected lot view.'},{status:400});
 if(t.baseCamp!=null&&(!Array.isArray(t.baseCamp)||t.baseCamp.length<3||t.baseCamp.length>512||t.baseCamp.some((p: {x:number;y:number})=>!p||!Number.isFinite(p.x)||!Number.isFinite(p.y)||!inLot(p,t.lot))))return Response.json({error:'Base camp must have 3–512 corners inside the map.'},{status:400});
 const db=getDb(),now=new Date().toISOString();
 const data={baseCamp:t.baseCamp,eventMode:t.eventMode||'free',straightEnds:t.straightEnds||'wide',lot:t.lot,name:t.name.trim(),notes:t.notes,gates:JSON.stringify(t.gates),closed:t.closed?1:0,scale:t.scale,updatedAt:now};
 if(t.id){
 const changed=await db.update(tracks).set({...data,revision:t.revision+1}).where(and(eq(tracks.id,t.id),eq(tracks.revision,t.revision))).returning();
 if(!changed.length)return Response.json({error:'This track changed since you opened it. Open the latest version, or save your changes as a different track.'},{status:409});
 return Response.json({...changed[0],gates:t.gates,closed:!!t.closed});
 }
 const row={...data,id:crypto.randomUUID(),createdAt:now,revision:1};await db.insert(tracks).values(row);return Response.json({...row,gates:t.gates,closed:!!t.closed},{status:201});
 }catch{return Response.json({error:'Could not save to the shared library. Your drawing is still open; please retry.'},{status:503})}
}
