import { type RefObject, useEffect, useRef, useState } from "react";
import type { TranscriptSection, Utterance } from "#api/episodes";
import { ChapterNav } from "#components/episode/ChapterNav";
import { Gloss } from "#components/ui/Gloss";
import { Timestamp } from "#components/ui/Timestamp";
import { arabic } from "#lib/format";

const sectionAnchor = (idx: number) => `section-${idx}`;

const sectionTitle = (s: TranscriptSection) => s.title?.trim() || `الجزء ${arabic(s.idx)}`;

// Long monologues still break now and then, so each paragraph has a nearby timestamp.
const MAX_PARAGRAPH_SECONDS = 60;

// A new paragraph at each change of speaker, or once one has run a minute.
function paragraphs(segments: Utterance[]): { first: Utterance; text: string }[] {
  const out: { first: Utterance; text: string }[] = [];
  for (const seg of segments) {
    const last = out.at(-1);
    if (last && !seg.speaker_change && seg.start - last.first.start < MAX_PARAGRAPH_SECONDS)
      last.text += ` ${seg.text}`;
    else out.push({ first: seg, text: seg.text });
  }
  return out;
}

// The section being read is the last one whose top has passed this line.
const READING_LINE = 96;

function useCurrentSection(root: RefObject<HTMLElement | null>, enabled: boolean) {
  const [current, setCurrent] = useState<number | null>(null);
  useEffect(() => {
    const el = root.current;
    if (!enabled || !el) return;
    let frame = 0;
    const update = () => {
      frame = 0;
      let idx: number | null = null;
      for (const s of el.querySelectorAll<HTMLElement>("section[data-idx]")) {
        if (s.getBoundingClientRect().top > READING_LINE) break;
        idx = Number(s.dataset.idx);
      }
      setCurrent(idx);
    };
    const onScroll = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, [root, enabled]);
  return current;
}

export function Transcript({ sections }: { sections: TranscriptSection[] }) {
  const root = useRef<HTMLDivElement>(null);
  const chaptered = sections.length > 1;
  const current = useCurrentSection(root, chaptered);

  const jump = (s: TranscriptSection) => {
    const id = sectionAnchor(s.idx);
    document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
    history.replaceState(history.state, "", `#${id}`);
  };

  return (
    <div ref={root}>
      {chaptered && (
        <div className="sticky top-0 z-10 -mx-1 mb-6 bg-paper/90 px-1 py-2 backdrop-blur supports-[backdrop-filter]:bg-paper/75">
          <ChapterNav sections={sections} current={current} title={sectionTitle} onJump={jump} />
        </div>
      )}
      <div className="space-y-10">
        {sections.map((s) => (
          <section
            key={s.id}
            id={sectionAnchor(s.idx)}
            data-idx={s.idx}
            className={chaptered ? "scroll-mt-16" : "scroll-mt-6"}
          >
            {chaptered && (
              <h3 className="mb-3 text-lg font-semibold sm:ps-[5.75rem]" dir="auto">
                {sectionTitle(s)}
              </h3>
            )}
            <div className="space-y-4">
              {paragraphs(s.segments).map(({ first, text }) => (
                <Gloss
                  key={first.idx}
                  margin={<Timestamp seconds={first.start} href={first.link} className="font-normal" />}
                >
                  <p className="font-read text-read text-ink" dir="auto">
                    {text}
                  </p>
                </Gloss>
              ))}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}
