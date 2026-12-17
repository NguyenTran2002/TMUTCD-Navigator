import { useEffect, useRef, useState } from "react";

import type { ChatEvent, ChatMessage, ChatRequest, Citation } from "../api/contract";
import { streamChat } from "../api/stream";
import { Composer } from "./Composer";
import { Message, type AssistantMessage, type ConversationMessage } from "./Message";
import "./chat.css";

let sequence = 0;

function nextKey(): string {
  sequence += 1;
  return `message-${sequence}`;
}

function applyEvent(message: AssistantMessage, event: ChatEvent): AssistantMessage {
  switch (event.type) {
    case "run_started":
    case "done":
      return message;
    case "step":
      return {
        ...message,
        steps: message.steps.some((step) => step.step_id === event.step_id)
          ? message.steps.map((step) => (step.step_id === event.step_id ? event : step))
          : [...message.steps, event],
      };
    case "answer_delta":
      return { ...message, text: message.text + event.text };
    case "citation":
      return message.citations.some((citation) => citation.id === event.id)
        ? message
        : { ...message, citations: [...message.citations, event] };
    case "error":
      return { ...message, error: event.message };
  }
}

export default function ChatPanel({
  showCitation,
  onCitation,
}: {
  showCitation: (id: string) => void;
  onCitation?: (citation: Citation) => void;
}) {
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [streaming, setStreaming] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const listRef = useRef<HTMLUListElement | null>(null);

  useEffect(() => {
    const list = listRef.current;
    if (list !== null) list.scrollTop = list.scrollHeight;
  }, [messages]);

  async function send(text: string, image: string | null): Promise<void> {
    if (streaming) return;
    const request: ChatRequest = {
      messages: [
        ...messages.map<ChatMessage>((message) =>
          message.role === "user"
            ? { role: "user", content: message.text, image: message.image }
            : { role: "assistant", content: message.text },
        ),
        { role: "user", content: text, image },
      ],
    };
    const userMessage: ConversationMessage = { key: nextKey(), role: "user", text, image };
    const assistantKey = nextKey();
    const assistant: AssistantMessage = {
      key: assistantKey,
      role: "assistant",
      text: "",
      steps: [],
      citations: [],
      running: true,
      error: null,
    };
    setMessages((prev) => [...prev, userMessage, assistant]);
    setStreaming(true);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      for await (const event of streamChat(request, controller.signal)) {
        if (event.type === "citation") onCitation?.(event);
        setMessages((prev) =>
          prev.map((message) =>
            message.key === assistantKey && message.role === "assistant"
              ? applyEvent(message, event)
              : message,
          ),
        );
      }
    } finally {
      setMessages((prev) =>
        prev.map((message) =>
          message.key === assistantKey && message.role === "assistant"
            ? { ...message, running: false }
            : message,
        ),
      );
      setStreaming(false);
      abortRef.current = null;
    }
  }

  return (
    <div className="chat">
      <ul className="chat-messages" ref={listRef} aria-label="Conversation">
        {messages.length === 0 ? (
          <li className="chat-hint">
            Ask about the Texas MUTCD. Answers arrive with citations you can open in the manual.
          </li>
        ) : null}
        {messages.map((message) => (
          <Message key={message.key} message={message} showCitation={showCitation} />
        ))}
      </ul>
      <Composer busy={streaming} onSend={send} onStop={() => abortRef.current?.abort()} />
    </div>
  );
}
