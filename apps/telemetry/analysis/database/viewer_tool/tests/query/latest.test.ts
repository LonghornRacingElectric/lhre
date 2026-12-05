import { expect, it } from "vitest";
import { latestSnapshot, readingAges } from "../../src/lib/query/latest";

it("restores stale readings without freshening them when another signal resumes", () => {
  const row = (signal: string, stamp: number, value: unknown) => ({signal, sample_time_ns:String(BigInt(stamp)*1_000_000n),ts:new Date(stamp).toISOString(),session_start_ms:"1",value});
  const snapshot = latestSnapshot([row("pack.hv_pack_v",1000,0),row("controls.enable",12000,false),row("pack.cells_v",1000,[])]);
  expect(snapshot.payload).toMatchObject({time:12000,pack:{hv_pack_v:0,cells_v:[]},controls:{enable:false}});
  expect(readingAges(snapshot.times,12000)).toMatchObject([{signal:"pack.hv_pack_v",stamp:1000,stale:true},{signal:"controls.enable",stamp:12000,stale:false},{signal:"pack.cells_v",stale:true}]);
  expect(readingAges(snapshot.times,16000).every(reading=>reading.stale)).toBe(true);
  const resumed=latestSnapshot([row("pack.hv_pack_v",20000,420),row("controls.enable",12000,false)]);
  expect(readingAges(resumed.times,20000)).toMatchObject([{signal:"pack.hv_pack_v",stale:false},{signal:"controls.enable",stale:true}]);
});
