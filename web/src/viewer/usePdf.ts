import { useEffect, useState } from "react";
import type { PageViewport } from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

export type PdfViewport = { width: number; height: number };
export type PdfRenderTask = { promise: Promise<void>; cancel(): void };
export type PdfPage = {
  getViewport(scale: number): PdfViewport;
  render(params: { canvas: HTMLCanvasElement; viewport: PdfViewport }): PdfRenderTask;
  cleanup(): void;
};
export type PdfDocument = {
  numPages: number;
  getPage(index: number): Promise<PdfPage>;
  getPageLabels(): Promise<string[] | null>;
  cleanup(): void;
};
export type PdfLoader = (url: string) => Promise<PdfDocument>;

/** Load a PDF through pdfjs-dist; the worker is emitted by Vite as an asset. */
export const loadPdf: PdfLoader = (url) =>
  import("pdfjs-dist").then((pdfjs) => {
    // Untouched, this would default to a relative ./pdf.worker.mjs that 404s.
    pdfjs.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;
    return pdfjs.getDocument({ url }).promise.then((doc) => ({
      numPages: doc.numPages,
      getPage: (index) =>
        doc.getPage(index).then((page) => ({
          getViewport: (scale) => page.getViewport({ scale }),
          render: (params) => {
            const task = page.render({
              canvas: params.canvas,
              viewport: params.viewport as PageViewport,
            });
            return { promise: task.promise, cancel: () => task.cancel() };
          },
          cleanup: () => page.cleanup(),
        })),
      getPageLabels: () => doc.getPageLabels(),
      cleanup: () => {
        void doc.cleanup();
      },
    }));
  });

export type PageSize = { width: number; height: number };

export type PdfState =
  | { state: "loading" }
  | { state: "error"; message: string }
  | { state: "ready"; doc: PdfDocument; sizes: PageSize[]; labels: string[] | null };

async function sizeOf(doc: PdfDocument, index: number): Promise<PageSize> {
  const page = await doc.getPage(index);
  const viewport = page.getViewport(1);
  return { width: viewport.width, height: viewport.height };
}

/**
 * Load a PDF and report it. Page sizes arrive in two waves: the first page's
 * size as soon as the document is open (so page slots can get their
 * aspect-ratio right away) and the rest together with the page labels.
 */
export function usePdf(url: string, loader: PdfLoader = loadPdf): PdfState {
  const [state, setState] = useState<PdfState>({ state: "loading" });

  useEffect(() => {
    let cancelled = false;
    let active: PdfDocument | null = null;
    setState({ state: "loading" });
    (async () => {
      let doc: PdfDocument;
      try {
        doc = await loader(url);
      } catch (error) {
        if (!cancelled) {
          setState({
            state: "error",
            message: error instanceof Error ? error.message : "Could not load the manual.",
          });
        }
        return;
      }
      if (cancelled) {
        doc.cleanup();
        return;
      }
      active = doc;
      try {
        const firstSize = await sizeOf(doc, 1);
        if (cancelled) return;
        setState({ state: "ready", doc, sizes: [firstSize], labels: null });
        const [labels, rest] = await Promise.all([
          doc.getPageLabels().catch(() => null),
          Promise.all(
            Array.from({ length: doc.numPages - 1 }, (_, i) => sizeOf(doc, i + 2)),
          ),
        ]);
        if (cancelled) return;
        setState({ state: "ready", doc, sizes: [firstSize, ...rest], labels });
      } catch {
        // A page that refuses to load leaves the viewer at the first size.
      }
    })();
    return () => {
      cancelled = true;
      active?.cleanup();
    };
  }, [url, loader]);

  return state;
}
