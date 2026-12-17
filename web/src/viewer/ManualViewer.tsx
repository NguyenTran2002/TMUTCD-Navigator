import { useEffect, useRef, useState, type FormEvent } from "react";

import type { Span } from "../api/contract";
import { aspectOf, toCssBox } from "./highlight";
import {
  loadPdf,
  usePdf,
  type PdfDocument,
  type PdfLoader,
  type PageSize,
  type PdfRenderTask,
} from "./usePdf";
import "./viewer.css";

export type CitationTarget = {
  id: string;
  pdfPage: number | null;
  spans: Span[];
};

const FALLBACK_SIZE: PageSize = { width: 612, height: 792 };
const ZOOM_STEP = 1.25;
const MIN_ZOOM = 0.5;
const MAX_ZOOM = 3;
const PAGE_MARGIN = 2;

/**
 * The 0-based index of the slot whose top edge is nearest the visible top of
 * the region: slotTops are the slots' offsets inside the region, scrollTop is
 * the region's scroll offset.
 */
export function nearestPageIndex(slotTops: number[], scrollTop: number): number {
  let best = 0;
  let bestDistance = Infinity;
  slotTops.forEach((top, index) => {
    const distance = Math.abs(top - scrollTop);
    if (distance < bestDistance) {
      bestDistance = distance;
      best = index;
    }
  });
  return best;
}

function scrollIntoView(el: HTMLElement | null, options: ScrollIntoViewOptions): void {
  el?.scrollIntoView?.(options);
}

function samePageSet(a: ReadonlySet<number>, b: ReadonlySet<number>): boolean {
  if (a.size !== b.size) return false;
  for (const value of a) if (!b.has(value)) return false;
  return true;
}

function PageCanvas({ doc, index, scale }: { doc: PdfDocument; index: number; scale: number }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (canvas === null || scale <= 0) return;
    let cancelled = false;
    let task: PdfRenderTask | null = null;
    void (async () => {
      try {
        const page = await doc.getPage(index);
        if (cancelled) return;
        const dpr = Math.max(1, window.devicePixelRatio || 1);
        const viewport = page.getViewport(scale * dpr);
        canvas.width = Math.max(1, Math.floor(viewport.width));
        canvas.height = Math.max(1, Math.floor(viewport.height));
        task = page.render({ canvas, viewport });
        await task.promise;
      } catch {
        // A page that refuses to render stays blank; zooming retries it.
      }
    })();
    return () => {
      cancelled = true;
      task?.cancel();
    };
  }, [doc, index, scale]);

  return <canvas ref={canvasRef} className="viewer-canvas" aria-hidden="true" />;
}

export default function ManualViewer({
  target,
  url = "/api/manual.pdf",
  loader = loadPdf,
}: {
  target: CitationTarget | null;
  url?: string;
  loader?: PdfLoader;
}) {
  const pdf = usePdf(url, loader);
  const ready = pdf.state === "ready";
  const doc = ready ? pdf.doc : null;
  const numPages = ready ? pdf.doc.numPages : 0;
  const sizes = ready ? pdf.sizes : [];
  const labels = ready ? pdf.labels : null;

  const [zoom, setZoom] = useState(1);
  const [fitScale, setFitScale] = useState(0);
  const [current, setCurrent] = useState(1);
  const [wanting, setWanting] = useState<ReadonlySet<number>>(new Set());
  const [gotoValue, setGotoValue] = useState("");

  const headingRef = useRef<HTMLHeadingElement | null>(null);
  const regionRef = useRef<HTMLDivElement | null>(null);
  const slotRefs = useRef(new Map<number, HTMLDivElement>());

  const referenceWidth = sizes[0]?.width ?? FALLBACK_SIZE.width;
  // Before the region's width is measured, draw at 1 point = 1 pixel.
  const pageScale = (fitScale > 0 ? fitScale : 1) * zoom;

  const sizeOfPage = (index: number): PageSize => sizes[index - 1] ?? sizes[0] ?? FALLBACK_SIZE;
  const labelForPage = (index: number): string =>
    labels && labels[index - 1] !== undefined ? labels[index - 1] : String(index);

  useEffect(() => {
    const region = regionRef.current;
    if (!region) return;
    const measure = () => {
      const width = region.clientWidth;
      if (width > 0) setFitScale((width - 16) / referenceWidth);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(region);
    return () => observer.disconnect();
  }, [referenceWidth]);

  // Render a slot's canvas once it comes near the visible region.
  useEffect(() => {
    if (!ready || numPages === 0) return;
    const region = regionRef.current;
    if (!region || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const index = Number((entry.target as HTMLElement).dataset.page);
          if (!Number.isInteger(index)) continue;
          setWanting((prev) => (prev.has(index) ? prev : new Set(prev).add(index)));
        }
      },
      { root: region, rootMargin: "100% 0px" },
    );
    slotRefs.current.forEach((slot) => observer.observe(slot));
    return () => observer.disconnect();
  }, [ready, numPages]);

  // Keep canvases only within PAGE_MARGIN of the current page, so far pages
  // free theirs; without an IntersectionObserver the band is the only source.
  useEffect(() => {
    if (!ready || numPages === 0) return;
    setWanting((prev) => {
      const next = new Set<number>();
      prev.forEach((index) => {
        if (Math.abs(index - current) <= PAGE_MARGIN) next.add(index);
      });
      if (typeof IntersectionObserver === "undefined") {
        for (let index = current - PAGE_MARGIN; index <= current + PAGE_MARGIN; index++) {
          if (index >= 1 && index <= numPages) next.add(index);
        }
      }
      return samePageSet(prev, next) ? prev : next;
    });
  }, [ready, numPages, current]);

  // Track the page whose top is nearest the visible top of the region.
  useEffect(() => {
    if (!ready || numPages === 0) return;
    const region = regionRef.current;
    if (!region) return;
    const update = () => {
      const tops: number[] = [];
      slotRefs.current.forEach((slot, index) => {
        tops[index - 1] = slot.offsetTop;
      });
      setCurrent((prev) => {
        const next = nearestPageIndex(tops, region.scrollTop) + 1;
        return next === prev ? prev : next;
      });
    };
    update();
    region.addEventListener("scroll", update);
    return () => region.removeEventListener("scroll", update);
  }, [ready, numPages, fitScale, zoom]);

  // A new citation: land on its page, centre its first box, then let a
  // screen reader know where they are.
  useEffect(() => {
    if (!ready || target === null) return;
    const page = target.pdfPage;
    if (page === null || !Number.isInteger(page) || page < 1 || page > numPages) return;
    const slot = slotRefs.current.get(page) ?? null;
    scrollIntoView(slot, { block: "start" });
    scrollIntoView(slot?.querySelector<HTMLElement>(".viewer-box") ?? null, { block: "center" });
    headingRef.current?.focus();
  }, [ready, target, numPages]);

  function handleGoto(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    const value = gotoValue.trim();
    setGotoValue("");
    if (value === "" || !ready) return;
    // A printed label wins over a raw page number when both match.
    let page: number | null = null;
    if (labels) {
      const labelIndex = labels.indexOf(value);
      if (labelIndex !== -1) page = labelIndex + 1;
    }
    if (page === null) {
      const number = Number(value);
      if (Number.isInteger(number) && number >= 1 && number <= numPages) page = number;
    }
    if (page === null) return;
    setCurrent(page);
    scrollIntoView(slotRefs.current.get(page) ?? null, { block: "start" });
  }

  function zoomBy(factor: number): void {
    setZoom((z) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, z * factor)));
  }

  return (
    <div className="viewer">
      <h2 className="viewer-heading" tabIndex={-1} ref={headingRef}>
        Manual
      </h2>
      <div className="viewer-toolbar">
        <p className="viewer-indicator">
          {ready ? `Page ${labelForPage(current)} (${current} of ${numPages})` : "Loading…"}
        </p>
        <form className="viewer-goto" onSubmit={handleGoto}>
          <label className="viewer-goto-label" htmlFor="viewer-goto">
            Go to page
          </label>
          <input
            id="viewer-goto"
            className="viewer-goto-input"
            type="text"
            inputMode="numeric"
            value={gotoValue}
            onChange={(event) => setGotoValue(event.target.value)}
            disabled={!ready}
          />
          <button className="viewer-goto-button" type="submit" disabled={!ready}>
            Go
          </button>
        </form>
        <div className="viewer-zoom">
          <button
            className="viewer-zoom-button"
            type="button"
            aria-label="Zoom out"
            onClick={() => zoomBy(1 / ZOOM_STEP)}
          >
            −
          </button>
          <button
            className="viewer-zoom-button"
            type="button"
            aria-label="Fit to width"
            onClick={() => setZoom(1)}
          >
            Fit
          </button>
          <button
            className="viewer-zoom-button"
            type="button"
            aria-label="Zoom in"
            onClick={() => zoomBy(ZOOM_STEP)}
          >
            +
          </button>
        </div>
      </div>
      {pdf.state === "error" ? (
        <p className="viewer-error" role="alert">
          {`The manual could not be loaded: ${pdf.message}`}
        </p>
      ) : null}
      <div className="viewer-region" ref={regionRef} role="region" aria-label="Manual pages">
        {ready && doc
          ? Array.from({ length: numPages }, (_, i) => i + 1).map((index) => {
              const size = sizeOfPage(index);
              const boxes = target ? target.spans.filter((span) => span.page === index) : [];
              return (
                <div
                  key={index}
                  ref={(el) => {
                    if (el) slotRefs.current.set(index, el);
                    else slotRefs.current.delete(index);
                  }}
                  className="viewer-page"
                  data-page={index}
                  aria-label={`Page ${labelForPage(index)}`}
                  style={{
                    width: `${size.width * pageScale}px`,
                    aspectRatio: aspectOf(size.width, size.height),
                  }}
                >
                  {wanting.has(index) ? (
                    <PageCanvas doc={doc} index={index} scale={pageScale} />
                  ) : null}
                  {boxes.map((span, i) => (
                    <div
                      key={`${index}-${i}`}
                      aria-hidden="true"
                      className="viewer-box"
                      style={toCssBox(span.bbox, size.width, size.height)}
                    />
                  ))}
                </div>
              );
            })
          : null}
      </div>
    </div>
  );
}
