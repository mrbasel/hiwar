import { Popover } from "@base-ui/react/popover";
import { ChevronDown, TableOfContents } from "lucide-react";
import { useRef, useState } from "react";
import type { TranscriptSection } from "#api/episodes";
import { panelClass } from "#components/ui/panel";
import { clock, cn } from "#lib/format";

// Jumps to a chapter of the transcript.
export function ChapterNav({
  sections,
  current,
  title,
  onJump,
}: {
  sections: TranscriptSection[];
  current: number | null;
  title: (s: TranscriptSection) => string;
  onJump: (s: TranscriptSection) => void;
}) {
  const [open, setOpen] = useState(false);
  const here = useRef<HTMLButtonElement>(null);
  const active = sections.find((s) => s.idx === current);

  const jump = (s: TranscriptSection) => {
    setOpen(false);
    onJump(s);
  };

  return (
    <Popover.Root open={open} onOpenChange={setOpen}>
      <Popover.Trigger
        className="flex h-9 max-w-full min-w-0 cursor-pointer items-center gap-2 rounded-control border border-rule bg-surface px-3 text-sm text-ink transition-colors duration-150 hover:border-ink/40 data-popup-open:border-accent [&_svg]:size-4 [&_svg]:shrink-0"
        aria-label="الانتقال إلى فصل"
      >
        <TableOfContents className="text-muted" />
        <span className="truncate" dir="auto">
          {active ? title(active) : "الفصول"}
        </span>
        <ChevronDown className="text-faint" />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner side="bottom" align="start" sideOffset={6} className="z-10">
          <Popover.Popup
            initialFocus={() => here.current ?? true}
            className={cn(
              panelClass,
              "max-h-[min(28rem,70vh)] w-[min(22rem,calc(100vw-2rem))] overflow-y-auto overscroll-contain",
            )}
          >
            <nav aria-label="فصول الحلقة" className="py-1">
              <ol>
                {sections.map((s) => {
                  const reading = s.idx === current;
                  return (
                    <li key={s.id}>
                      <button
                        type="button"
                        ref={reading ? here : undefined}
                        onClick={() => jump(s)}
                        aria-current={reading ? "location" : undefined}
                        className={cn(
                          "flex w-full cursor-pointer items-baseline gap-3 px-3 py-1.5 text-start transition-colors duration-150 outline-none hover:bg-sunken focus-visible:bg-sunken",
                          reading && "font-semibold",
                        )}
                      >
                        <span
                          className={cn(
                            "h-3.5 w-0.5 shrink-0 self-center rounded-full",
                            reading ? "bg-accent" : "bg-transparent",
                          )}
                        />
                        <span className="min-w-0 flex-1" dir="auto">
                          {title(s)}
                        </span>
                        <span className="shrink-0 text-xs text-faint tabular-nums [direction:ltr]">
                          {clock(s.start)}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ol>
            </nav>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}
