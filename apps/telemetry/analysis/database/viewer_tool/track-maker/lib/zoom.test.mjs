import assert from 'node:assert/strict';
import {imageAnchor,anchorScrollDelta,zoomStage} from './zoom.ts';
for(const [vw,vh,iw,ih] of [[390,780,358,374],[390,780,358,191],[1280,600,520,560]]){
 let z=1,stage=zoomStage(iw,ih,vw,vh),sx=(stage.width-vw)/2,sy=(stage.height-vh)/2;
 const rect=()=>({left:(stage.width-iw*z)/2-sx,top:(stage.height-ih*z)/2-sy,width:iw*z,height:ih*z});
 const first=rect(),target={x:first.left+first.width*.23,y:first.top+first.height*.77};
 const anchor=imageAnchor(first,target);
 for(const [next,dx,dy] of [[1.1,0,0],[1.8,8,-6],[3.5,-4,10],[1.4,5,-5],[.6,0,0],[.6,12,9],[1,0,0]]){
  z=next;stage=zoomStage(iw*z,ih*z,vw,vh);target.x+=dx;target.y+=dy;
  const delta=anchorScrollDelta(rect(),anchor,target);sx=Math.max(0,Math.min(stage.width-vw,sx+delta.x));sy=Math.max(0,Math.min(stage.height-vh,sy+delta.y));
  const r=rect();assert.ok(Math.abs(r.left+anchor.fx*r.width-target.x)<1e-8);assert.ok(Math.abs(r.top+anchor.fy*r.height-target.y)<1e-8);
 }
}
// The former no-overflow layout cannot correct a vertical pinch anchor.
const old={left:16,top:0,width:358,height:191},point={x:100,y:150};const a=imageAnchor(old,point);
assert.ok(anchorScrollDelta({...old,width:716,height:382},a,point).y>100);
console.log('Pinch anchoring passed: off-center portrait/landscape, zoom in/out, moving midpoint, constant-distance two-finger pan, and unclamped short-image axes.');
