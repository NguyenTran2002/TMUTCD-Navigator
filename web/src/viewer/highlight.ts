export type CssBox = { left: string; top: string; width: string; height: string };

/**
 * A bbox in PDF points (top-left origin, in page coordinates) as CSS
 * percentages of a page whose width and height are given in the same points.
 */
export function toCssBox(bbox: number[], pageWidth: number, pageHeight: number): CssBox {
  const [x0 = 0, y0 = 0, x1 = 0, y1 = 0] = bbox;
  const percent = (value: number, of: number): string =>
    `${Math.max(0, (100 * value) / (of || 1))}%`;
  return {
    left: percent(x0, pageWidth),
    top: percent(y0, pageHeight),
    width: percent(x1 - x0, pageWidth),
    height: percent(y1 - y0, pageHeight),
  };
}

/**
 * The CSS aspect-ratio of a page sized in points, so a slot keeps the right
 * proportions before its canvas has rendered.
 */
export function aspectOf(width: number, height: number): string {
  return `${width} / ${height}`;
}
