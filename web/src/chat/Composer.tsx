import { useState } from "react";

import { resizeToJpeg } from "./image";

export function Composer({
  busy,
  onSend,
  onStop,
}: {
  busy: boolean;
  onSend: (text: string, image: string | null) => void;
  onStop: () => void;
}) {
  const [text, setText] = useState("");
  const [image, setImage] = useState<string | null>(null);
  const [resizing, setResizing] = useState(false);
  const [imageError, setImageError] = useState<string | null>(null);

  const canSend = !busy && !resizing && (text.trim().length > 0 || image !== null);

  function submit() {
    if (!canSend) return;
    onSend(text, image);
    setText("");
    setImage(null);
    setImageError(null);
  }

  async function attach(file: File | null) {
    if (file === null) return;
    setResizing(true);
    setImageError(null);
    try {
      setImage(await resizeToJpeg(file));
    } catch (error) {
      setImageError(error instanceof Error ? error.message : "Could not read that photo.");
    } finally {
      setResizing(false);
    }
  }

  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {image !== null && (
        <div className="composer-preview">
          <img
            className="composer-thumb"
            src={`data:image/jpeg;base64,${image}`}
            alt="Attached photo preview"
          />
          <button
            type="button"
            className="composer-remove"
            aria-label="Remove photo"
            onClick={() => setImage(null)}
          >
            <span aria-hidden="true">✕</span> Remove
          </button>
        </div>
      )}
      {resizing ? <p className="composer-note">Resizing photo…</p> : null}
      {imageError !== null && (
        <p className="composer-note chat-error" role="alert">
          {imageError}
        </p>
      )}
      <textarea
        className="composer-input"
        aria-label="Ask about the Texas MUTCD"
        rows={3}
        placeholder="Ask about the Texas MUTCD"
        value={text}
        disabled={busy}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            submit();
          }
        }}
      />
      <label className="composer-attach" htmlFor="composer-photo">
        <input
          id="composer-photo"
          className="composer-file"
          type="file"
          accept="image/*"
          disabled={busy || resizing}
          onChange={(event) => {
            void attach(event.target.files?.[0] ?? null);
            event.target.value = "";
          }}
        />
        Attach a photo
      </label>
      {busy ? (
        <button type="button" className="composer-stop" onClick={onStop}>
          Stop
        </button>
      ) : (
        <button type="submit" className="composer-send" disabled={!canSend}>
          Send
        </button>
      )}
    </form>
  );
}
