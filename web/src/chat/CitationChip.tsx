import type { Citation } from "../api/contract";

const PTYPE_CLASSES: Record<string, string> = {
  standard: "ptype-standard",
  guidance: "ptype-guidance",
  option: "ptype-option",
  support: "ptype-support",
};

export function CitationChip({
  citation,
  onOpen,
}: {
  citation: Citation;
  onOpen: (id: string) => void;
}) {
  const ptypeClass = citation.ptype ? PTYPE_CLASSES[citation.ptype.toLowerCase()] : undefined;
  const name = [citation.label, citation.ptype ?? null, `page ${citation.page_label}`]
    .filter((part): part is string => part !== null && part !== "")
    .join(", ");

  return (
    <li className="chip-item">
      <button
        type="button"
        className="chip"
        aria-label={name}
        onClick={() => onOpen(citation.id)}
      >
        <span className="chip-label">{citation.label}</span>
        {citation.ptype ? (
          <span className={`chip-ptype${ptypeClass ? ` ${ptypeClass}` : ""}`}>
            {citation.ptype}
          </span>
        ) : null}
        <span className="chip-page">page {citation.page_label}</span>
      </button>
    </li>
  );
}
