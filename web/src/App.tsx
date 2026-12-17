import { useEffect, useRef, useState } from "react";

import type { Citation, Span } from "./api/contract";
import ChatPanel from "./chat/ChatPanel";
import ManualViewer, { type CitationTarget } from "./viewer/ManualViewer";

type Health = { state: "checking" } | { state: "online"; version: string } | { state: "offline" };

function useApiHealth(): Health {
  const [health, setHealth] = useState<Health>({ state: "checking" });

  useEffect(() => {
    let cancelled = false;
    fetch("/api/health")
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const body = (await response.json()) as { version: string };
        if (!cancelled) setHealth({ state: "online", version: body.version });
      })
      .catch(() => {
        if (!cancelled) setHealth({ state: "offline" });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return health;
}

function statusText(health: Health): string {
  switch (health.state) {
    case "checking":
      return "Checking the API…";
    case "online":
      return `API online · v${health.version}`;
    case "offline":
      return "API unreachable";
  }
}

type Unit = {
  id: string;
  kind: string;
  label: string;
  ptype: string | null;
  section: string | null;
  section_title: string | null;
  text: string;
  page_label: string | null;
  pdf_page: number | null;
  spans: Span[];
  caption?: string | null;
};

export default function App() {
  const health = useApiHealth();
  const [target, setTarget] = useState<CitationTarget | null>(null);
  const cited = useRef(new Map<string, Citation>());

  const showCitation = (id: string) => {
    const remembered = cited.current.get(id);
    if (remembered) {
      setTarget({ id, pdfPage: remembered.pdf_page, spans: remembered.spans });
      return;
    }
    // Not in this conversation yet: ask the API what the id points at.
    fetch(`/api/units/${encodeURIComponent(id)}`)
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return (await response.json()) as Unit;
      })
      .then((unit) => setTarget({ id: unit.id, pdfPage: unit.pdf_page, spans: unit.spans }))
      .catch(() => {});
  };

  return (
    <div className="app">
      <header className="app-header">
        <div>
          <h1>TMUTCD Navigator</h1>
          <p className="lede">
            Answers about the Texas Manual on Uniform Traffic Control Devices, each one cited to
            the manual.
          </p>
        </div>
        <p className={`status status-${health.state}`} role="status">
          {statusText(health)}
        </p>
      </header>
      <div className="panes">
        <section className="pane pane-chat" aria-label="Chat">
          <ChatPanel
            showCitation={showCitation}
            onCitation={(citation) => cited.current.set(citation.id, citation)}
          />
        </section>
        <section className="pane pane-manual" aria-label="Manual">
          <ManualViewer target={target} />
        </section>
      </div>
    </div>
  );
}
