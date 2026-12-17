import { Fragment, type ReactNode } from "react";

import type { Citation, Step } from "../api/contract";
import { CitationChip } from "./CitationChip";

export type UserMessage = {
  key: string;
  role: "user";
  text: string;
  image: string | null;
};

export type AssistantMessage = {
  key: string;
  role: "assistant";
  text: string;
  steps: Step[];
  citations: Citation[];
  running: boolean;
  error: string | null;
};

export type ConversationMessage = UserMessage | AssistantMessage;

/**
 * Answer text as plain text, with each [[id]] marker replaced by a numbered
 * superscript reference, numbered by first appearance.
 */
function renderAnswer(
  text: string,
  citations: Citation[],
  showCitation: (id: string) => void,
): ReactNode[] {
  const nodes: ReactNode[] = [];
  const numbers = new Map<string, number>();
  const parts = text.split(/\[\[([^\[\]]+)\]\]/g);
  parts.forEach((part, index) => {
    if (index % 2 === 0) {
      if (part !== "") nodes.push(<Fragment key={`text-${index}`}>{part}</Fragment>);
      return;
    }
    const id = part;
    let number = numbers.get(id);
    if (number === undefined) {
      number = numbers.size + 1;
      numbers.set(id, number);
    }
    const cited = citations.find((citation) => citation.id === id);
    nodes.push(
      <button
        key={`cite-${id}-${index}`}
        type="button"
        className="cite-ref"
        aria-label={`Citation ${number}${cited ? `: ${cited.label}` : ""}`}
        onClick={() => showCitation(id)}
      >
        [{number}]
      </button>,
    );
  });
  return nodes;
}

function stepMark(status: Step["status"]): string {
  if (status === "running") return "…";
  if (status === "done") return "✓";
  return "✕";
}

function Steps({ steps, running }: { steps: Step[]; running: boolean }) {
  const list = (
    <ul className="steps" aria-live={running ? "polite" : undefined}>
      {steps.map((step) => (
        <li
          key={step.step_id}
          className={step.parent_id ? "step step-nested" : "step"}
          data-status={step.status}
        >
          <span aria-hidden="true">{stepMark(step.status)}</span>
          <span className="step-title">
            {step.title}
            {step.detail ? ` — ${step.detail}` : ""}
          </span>
        </li>
      ))}
    </ul>
  );
  if (running) return list;
  return (
    <details className="steps-fold">
      <summary>Steps</summary>
      {list}
    </details>
  );
}

export function Message({
  message,
  showCitation,
}: {
  message: ConversationMessage;
  showCitation: (id: string) => void;
}) {
  if (message.role === "user") {
    return (
      <li className="chat-message chat-message-user">
        <div className="chat-bubble">
          {message.image !== null && (
            <img
              className="chat-photo"
              src={`data:image/jpeg;base64,${message.image}`}
              alt="Attached photo"
            />
          )}
          <p className="chat-text">{message.text}</p>
        </div>
      </li>
    );
  }

  return (
    <li className="chat-message chat-message-assistant">
      <div className="chat-bubble">
        {message.text !== "" ? (
          <p className="answer">{renderAnswer(message.text, message.citations, showCitation)}</p>
        ) : message.running ? (
          <p className="answer answer-empty">…</p>
        ) : null}
        {message.citations.length > 0 && (
          <ul className="chips" aria-label="Citations">
            {message.citations.map((citation) => (
              <CitationChip key={citation.id} citation={citation} onOpen={showCitation} />
            ))}
          </ul>
        )}
        {message.steps.length > 0 && <Steps steps={message.steps} running={message.running} />}
        {message.error !== null && (
          <p className="chat-error" role="alert">
            {message.error}
          </p>
        )}
      </div>
    </li>
  );
}
