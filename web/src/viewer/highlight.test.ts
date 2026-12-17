import { describe, expect, it } from "vitest";

import { aspectOf, toCssBox } from "./highlight";

describe("toCssBox", () => {
  it("maps a bbox in PDF points to CSS percentages of the page", () => {
    expect(toCssBox([0, 0, 612, 792], 612, 792)).toEqual({
      left: "0%",
      top: "0%",
      width: "100%",
      height: "100%",
    });

    const box = toCssBox([50, 100, 150, 200], 612, 792);
    expect(parseFloat(box.left)).toBeCloseTo((50 / 612) * 100, 6);
    expect(parseFloat(box.top)).toBeCloseTo((100 / 792) * 100, 6);
    expect(parseFloat(box.width)).toBeCloseTo((100 / 612) * 100, 6);
    expect(parseFloat(box.height)).toBeCloseTo((100 / 792) * 100, 6);
  });

  it("keeps the right percentages at any page size", () => {
    const box = toCssBox([10, 20, 310, 100], 612, 792);
    expect(parseFloat(box.left)).toBeCloseTo((10 / 612) * 100, 6);
    expect(parseFloat(box.top)).toBeCloseTo((20 / 792) * 100, 6);
    expect(parseFloat(box.width)).toBeCloseTo((300 / 612) * 100, 6);
    expect(parseFloat(box.height)).toBeCloseTo((80 / 792) * 100, 6);
  });

  it("never reports a negative size", () => {
    const box = toCssBox([50, 50, 40, 40], 612, 792);
    expect(parseFloat(box.width)).toBe(0);
    expect(parseFloat(box.height)).toBe(0);
  });
});

describe("aspectOf", () => {
  it("gives the CSS aspect-ratio of a page", () => {
    expect(aspectOf(612, 792)).toBe("612 / 792");
    expect(aspectOf(800, 600)).toBe("800 / 600");
  });
});
