import cota from './landmarks/cota-lot-e.json';
import type {Point} from './geometry';
import southApron from './landmarks/pickle-left-south-apron.json';
import northAisle from './landmarks/pickle-right-north-aisle.json';
// Original source capture r-1c0.jpg: 20 ft scale bar tick centers at x=322 and x=417.
// Rigid aligned exports preserve native pixel distances. Map measurement, not a survey.
export const ESTIMATED_PX_PER_M=95/6.096;
// Explicit image landmarks: visible painted line endpoints and T intersections, not a uniform grid.
const marks=(name:string,points:number[][]):Point[]=>points.map(([x,y],i)=>({x,y,landmark:`${name}-${i+1}`}));
const left:Point[]=[];
const add=(name:string,x:number,ys:number[])=>left.push(...marks(name,ys.map(y=>[x,y])));
add('west-row-inner',978,[265,305,346,387,427,468,507,547,588,628,669,710,749,789,830,870,911,951,992]);
add('west-row-outer-left',907,[265,305,346,387,427,468,507,547,588,628,669,710,749,789,830,870,911,951,992]);
add('west-row-outer-right',1051,[265,305,346,387,427,468,507,547,588,628,669,710,749,789,830,870,911,951,992]);
add('east-row-inner',1249,[265,305,346,387,427,468,507,547,588,628,669,710,749,789,830,870,911,951,992]);
add('east-row-left',1177,[265,305,346,387,427,468,507,547,588,628,669,710,749,789,830,870,911,951,992]);
add('east-row-right',1323,[265,305,346,387,427,468,507,547,588,628,669,710,749,789,830,870,911,951,992]);
add('median-parking',719,[112,153,194,234,275,316,356,397,508,548,589,629,670,711,751,792,832,873,913,954,994,1035]);
add('median-line-end',791,[112,153,194,234,275,316,356,397,508,548,589,629,670,711,751,792,832,873,913,954,994,1035]);
left.push(...marks('south-cross-row',[[367,1339],[417,1339],[469,1339],[519,1339],[570,1339],[621,1339],[671,1339],[722,1339],[773,1339],[823,1339],[874,1339],[925,1339],[975,1339],[1026,1339],[1077,1339],[1127,1339],[1178,1339],[1229,1339],[1279,1339],[1327,1339]]));
// Additional explicitly visible ends in the western bank and diagonal southern rows.
add('west-bank-east-end',635,[190,231,272,313,354,477,518,559,600,641,682,723,846,887,928,969,1010,1051]);
add('west-bank-curb',672,[190,231,272,313,354,477,518,559,600,641,682,723,846,887,928,969,1010,1051]);
left.push(...marks('north-parking-ends',[[899,69],[900,106],[1001,69],[1001,105],[1103,69],[1104,105],[1205,69],[1206,105],[1306,70],[1307,106]]));
left.push(...marks('south-diagonal-north-end',[[468,1278],[519,1278],[570,1278],[621,1278],[672,1278],[723,1278],[774,1278],[825,1278],[876,1278],[927,1278],[978,1278],[1029,1278],[1080,1278],[1131,1278],[1182,1278],[1233,1278],[1284,1278]]));
left.push(...marks('south-diagonal-south-end',[[417,1405],[468,1405],[519,1405],[570,1405],[621,1405],[672,1405],[723,1405],[774,1405],[825,1405],[876,1405],[927,1405],[978,1405],[1029,1405],[1080,1405],[1131,1405],[1182,1405],[1233,1405],[1284,1405]]));
// Official south-apron node revision; source hash and feature provenance live with the data.
left.push(...southApron.nodes.map(({x,y,landmark})=>({x,y,landmark})));
const right:Point[]=[];
for(const [name,y,xs] of [
 ['north-edge',59,[238,278,318,358,398,438,478,518,558,598,638,678,718,758,798,838,878,918,958,998,1038,1078,1118,1158,1198,1238,1278,1318,1358]],
 ['upper-spine',357,[199,238,278,318,358,398,438,478,518,558,598,638,678,718,758,798,838,878,918,958,998,1038,1078,1118,1158,1198]],
 ['upper-end',286,[199,238,278,318,358,398,438,478,518,558,598,638,678,718,758,798,838,878,918,958,998,1038]],
 ['upper-end-south',430,[199,238,278,318,358,398,438,478,518,558,598,638,678,718,758,798,838,878,918,958,998,1038]],
 ['middle-spine',695,[198,238,278,318,358,398,438,478,518,558,598,638,678,718,758,798,838,878,918,958,998,1038]],
 ['middle-end-north',623,[198,238,278,318,358,398,438,478,518,558,598,638,678,718,758,798,838,878,918,958,998,1038]],
 ['middle-end-south',767,[198,238,278,318,358,398,438,478,518,558,598,638,678,718,758,798,838,878,918,958,998]],
 ['south-spine',1030,[195,235,275,315,355,395,435,475,515,555,595,635,675,715,755,795,835,875,915]],
 ['south-end-north',957,[195,235,275,315,355,395,435,475,515,555,595,635,675,715,755,795,835,875,915]],
 ['south-end-south',1102,[195,235,275,315,355,395,435,475,515,555,595,635,675,715,755,795,835,875,915]]
] as [string,number,number[]][])right.push(...marks(name,xs.map(x=>[x,y])));
// Official north-row endpoint revision; both-lots coordinates derive below.
right.push(...northAisle.nodes.map(({x,y,landmark})=>({x,y,landmark})));
export const lots=[
{id:'left',name:'Pickle · Left lot',subtitle:'West lot',image:'/lots/pickle-left-lot-aligned.png',width:1610,height:1684,mapHeight:1646,notes:'Western parking lot. Landmark snapping follows painted parking-line endpoints and intersections.',landmarks:left},
{id:'right',name:'Pickle · Right lot',subtitle:'East lot',image:'/lots/pickle-right-lot-aligned.png',width:1461,height:1409,mapHeight:1371,notes:'Eastern parking lot. Landmark snapping follows painted parking-line endpoints and intersections.',landmarks:right},
{id:'both',name:'Pickle · Both lots',subtitle:'Connected course',image:'/lots/pickle-both-lots-aligned.png',width:3286,height:1752,mapHeight:1714,notes:'Both lots and the north and south connecting roads. Uses the same image scale as each individual lot.',landmarks:[...left.map(p=>({...p,y:p.y+68})),...right.map(p=>({...p,x:p.x+1825,y:p.y+84}))]},
// Native zoom-21 Web Mercator pixels at the latitude of Lot E.
{id:'cota-e',name:'COTA · Lot E',subtitle:'Circuit of The Americas',image:'/lots/cota-lot-e.png',width:3780,height:2368,mapHeight:2310,scale:2**29/(40075016.6856*Math.cos(30.1391*Math.PI/180)),notes:'Lot E on COTA Boulevard. Snap to mapped parking-stripe ends and intersections.',landmarks:cota.nodes}
];
