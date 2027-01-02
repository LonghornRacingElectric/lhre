import { expect, it } from "vitest";
import { nextArgs } from "../../tools/next-args.mjs";

it("keeps the viewer on this computer", () => {
  expect(nextArgs("dev")).toEqual(["dev", "--turbopack", "--port", "3001", "--hostname", "127.0.0.1"]);
  expect(nextArgs("dev", ["--port", "4000"])).toContain("127.0.0.1");
  expect(nextArgs("start", ["-p", "3001"])).toEqual(["start", "--hostname", "127.0.0.1", "-p", "3001"]);
});

it("listens elsewhere only when the caller names a hostname", () => {
  for (const extra of [["--hostname", "0.0.0.0"], ["--hostname=0.0.0.0"], ["-H", "0.0.0.0"]]) {
    for (const mode of ["dev", "start"]) expect(nextArgs(mode, extra)).not.toContain("127.0.0.1");
  }
});
