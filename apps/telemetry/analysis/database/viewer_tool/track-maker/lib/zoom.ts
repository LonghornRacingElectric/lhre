export type ZoomAnchor={fx:number;fy:number};
export type ClientPoint={x:number;y:number};
export type ImageRect={left:number;top:number;width:number;height:number};
export function imageAnchor(rect:ImageRect,point:ClientPoint):ZoomAnchor{
 return {fx:(point.x-rect.left)/rect.width,fy:(point.y-rect.top)/rect.height};
}
export function anchorScrollDelta(rect:ImageRect,anchor:ZoomAnchor,target:ClientPoint){
 return {x:rect.left+anchor.fx*rect.width-target.x,y:rect.top+anchor.fy*rect.height-target.y};
}
// Full viewport gutters permit anchored zoom even while the image is smaller
// than the viewport on one axis. Without them scrollTop/Left clamps to zero.
export function zoomStage(width:number,height:number,viewportWidth:number,viewportHeight:number){
 return {width:Math.max(width,viewportWidth)+2*viewportWidth,height:Math.max(height,viewportHeight)+2*viewportHeight};
}
