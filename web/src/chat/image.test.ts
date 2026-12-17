import { describe, expect, it } from "vitest";

import { fitWithin } from "./image";

describe("fitWithin", () => {
  it("leaves images already within the limit untouched", () => {
    expect(fitWithin(100, 2048)).toEqual({ width: 100, height: 2048 });
    expect(fitWithin(800, 600, 1024)).toEqual({ width: 800, height: 600 });
  });

  it("scales the longest side down to the limit and keeps the ratio", () => {
    expect(fitWithin(4096, 2048)).toEqual({ width: 2048, height: 1024 });
    expect(fitWithin(2048, 8192)).toEqual({ width: 512, height: 2048 });
    expect(fitWithin(3000, 3000, 2048)).toEqual({ width: 2048, height: 2048 });
  });

  it("defaults the limit to 2048", () => {
    expect(fitWithin(10000, 10000)).toEqual({ width: 2048, height: 2048 });
  });

  it("never rounds a side below one pixel", () => {
    expect(fitWithin(1, 100000)).toEqual({ width: 1, height: 2048 });
  });
});
