"use client";

import { type ReactNode, useEffect, useRef } from "react";

import type { components } from "@/lib/api-types";

type Passage = components["schemas"]["PassageOut"];

/** Shows the uploaded text as plain text. Markdown and HTML are never interpreted. */
export function SourceText(props: { source: string; passages: Passage[]; selected?: string }) {
  const { source, passages, selected } = props;
  const target = useRef<HTMLElement>(null);

  useEffect(() => {
    target.current?.scrollIntoView({ block: "center" });
    target.current?.focus({ preventScroll: true });
  }, [selected]);

  // Offsets count code points, but JavaScript strings count UTF-16 units.
  const characters = Array.from(source);
  const parts: ReactNode[] = [];
  let position = 0;
  for (const passage of passages) {
    const isSelected = passage.section === selected;
    parts.push(
      characters.slice(position, passage.start_offset).join(""),
      <section
        key={passage.passage_id}
        ref={isSelected ? target : undefined}
        tabIndex={isSelected ? -1 : undefined}
        aria-label={`Passage ${passage.section}`}
        className={isSelected ? "passage passage-selected" : "passage"}
      >
        {characters.slice(passage.start_offset, passage.end_offset).join("")}
      </section>,
    );
    position = passage.end_offset;
  }
  parts.push(characters.slice(position).join(""));
  return <div className="source">{parts}</div>;
}
