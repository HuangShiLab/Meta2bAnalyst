import { AlertTriangle } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * Says when a result was not produced by the method its title names, and
 * when a module's own null calibration asks to be read with the result.
 *
 * The backend labels every stand-in (`is_approximation`, `engine` such as
 * `python::lefse-reimplementation`), but the pages never showed it: a LEfSe
 * run on the sample data was a Kruskal-Wallis screen under the LEfSe title.
 * The normalised result keeps those labels in its statistics block.
 *
 * A module whose null simulation showed miscalibrated P values puts a
 * `calibration_note` in its statistics block (differential prevalence,
 * metabolite class enrichment); the note is shown here, under the same
 * amber, whether or not the module is an approximation.
 */
export function EngineNotice({
  stats,
  className,
}: {
  stats?: Record<string, unknown>;
  className?: string;
}) {
  if (!stats) return null;
  const engine = String(stats.engine ?? stats.provenance_engine ?? "");
  const approximate =
    stats.is_approximation === true ||
    stats.is_validated === false ||
    /^(python|python-approx|unvalidated|mock)/i.test(engine);
  const calibrationNote =
    typeof stats.calibration_note === "string" ? stats.calibration_note.trim() : "";
  if (!approximate && !calibrationNote) return null;
  const note = typeof stats.approximation_note === "string" ? stats.approximation_note : "";
  // a result that ran another test than the one its page offered (ALDEx2-style
  // with three or more groups and no pair named)
  const testNote = typeof stats.test_note === "string" ? stats.test_note : "";
  return (
    <div
      data-testid="engine-notice"
      role="note"
      className={cn(
        "flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900",
        className,
      )}
    >
      <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
      <div className="space-y-1">
        {approximate && (
          <p className="font-medium">
            Python approximation — not the published method. Do not report these numbers under the
            method&apos;s name.
          </p>
        )}
        {testNote && <p className="font-medium">{testNote}</p>}
        {engine && approximate && <p className="font-mono">{engine}</p>}
        {note && <p>{note}</p>}
        {calibrationNote && <p data-testid="calibration-note">{calibrationNote}</p>}
      </div>
    </div>
  );
}
