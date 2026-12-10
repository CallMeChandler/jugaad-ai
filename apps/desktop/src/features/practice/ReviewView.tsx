import type { DimensionResult, PracticeInterview, ReviewQuestion } from "@jugaad/contracts";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, Download, Minus, RotateCcw, X } from "lucide-react";

import { Button } from "../../components/ui/button";
import { Badge, Banner, Card, PageHeader, Spinner } from "../../components/ui/misc";
import { api, describeError, saveBlob } from "../../lib/api";
import { useNav } from "../../store/nav";
import { formatSeconds, KIND_LABELS, trackLabel } from "./labels";

const DIMENSION_STATUS: Record<
  DimensionResult["status"],
  { label: string; tone: "accent" | "warn" | "neutral"; Icon: typeof Check }
> = {
  observed: { label: "Evidence found", tone: "accent", Icon: Check },
  not_observed: { label: "Not observed", tone: "warn", Icon: X },
  not_assessed: { label: "Not assessed", tone: "neutral", Icon: Minus },
};

const PART_LABEL = (part: string): string =>
  part === "answer"
    ? "your answer"
    : part === "code"
      ? "your code"
      : part.replace(/^follow_up_(\d+)(_code)?$/, (_m, n: string, c?: string) =>
          c ? `code in follow-up ${n}` : `follow-up ${n}`,
        );

function QuestionReview({ q }: { q: ReviewQuestion }) {
  const headingId = `review-q-${q.index}`;
  return (
    <Card className="p-5">
      <section aria-labelledby={headingId}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <h3 id={headingId} className="font-semibold">
            {q.index + 1}. {q.text}
          </h3>
          <Badge tone={q.status === "answered" ? "accent" : "neutral"}>
            {q.status.replace("_", " ")}
          </Badge>
        </div>
        <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-4">
          <div>
            <dt className="text-muted">Type</dt>
            <dd>{KIND_LABELS[q.kind]}</dd>
          </div>
          <div>
            <dt className="text-muted">Time</dt>
            <dd>
              {q.time_used_s !== null ? formatSeconds(q.time_used_s) : "—"}
              {q.time_limit_s !== null ? ` / ${formatSeconds(q.time_limit_s)} guide` : ""}
            </dd>
          </div>
          <div>
            <dt className="text-muted">Words</dt>
            <dd>{q.word_count}</dd>
          </div>
          <div>
            <dt className="text-muted">Hints used</dt>
            <dd>
              {q.hints_used} of {q.hints_total}
            </dd>
          </div>
          <div>
            <dt className="text-muted">Filler words</dt>
            <dd>
              {q.filler.total}
              {q.filler.total > 0
                ? ` (${Object.entries(q.filler.terms)
                    .map(([t, n]) => `${t} ×${n}`)
                    .join(", ")})`
                : ""}
            </dd>
          </div>
          {q.pace_wpm !== null ? (
            <div>
              <dt className="text-muted">Approx. pace</dt>
              <dd>{q.pace_wpm} words/min</dd>
            </div>
          ) : null}
          <div>
            <dt className="text-muted">Follow-ups</dt>
            <dd>{q.follow_ups_asked}</dd>
          </div>
        </dl>
        <table className="mt-4 w-full text-left text-sm">
          <caption className="sr-only">Rubric points for question {q.index + 1}</caption>
          <thead className="text-xs text-muted">
            <tr>
              <th scope="col" className="py-1 pr-3 font-medium">
                Rubric point
              </th>
              <th scope="col" className="py-1 pr-3 font-medium">
                Result
              </th>
              <th scope="col" className="py-1 font-medium">
                Evidence from your words
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {q.dimensions.map((d) => {
              const s = DIMENSION_STATUS[d.status];
              return (
                <tr key={d.id} className="align-top">
                  <th scope="row" className="py-2 pr-3 font-normal">
                    {d.label}
                  </th>
                  <td className="py-2 pr-3">
                    <Badge tone={s.tone}>
                      <s.Icon className="h-3 w-3" aria-hidden /> {s.label}
                    </Badge>
                  </td>
                  <td className="py-2">
                    {d.evidence.length > 0 ? (
                      <ul className="space-y-1">
                        {d.evidence.map((e) => (
                          <li key={`${e.part}:${e.quote}`}>
                            <q className="whitespace-pre-wrap">{e.quote}</q>{" "}
                            <span className="text-xs text-muted">— {PART_LABEL(e.part)}</span>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <span className="text-muted">—</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {q.missed.length > 0 ? (
          <div className="mt-3 text-sm">
            <h4 className="font-medium">Not observed in your answer</h4>
            <p className="text-muted">{q.missed.join(" · ")}</p>
          </div>
        ) : null}
        {q.drills.length > 0 ? (
          <div className="mt-3 text-sm">
            <h4 className="font-medium">Suggested drills</h4>
            <ul className="list-disc pl-5">
              {q.drills.map((d) => (
                <li key={d}>{d}</li>
              ))}
            </ul>
          </div>
        ) : null}
        {q.notes.length > 0 ? (
          <ul className="mt-3 space-y-0.5 text-xs text-muted">
            {q.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        ) : null}
      </section>
    </Card>
  );
}

export function ReviewView({ interview }: { interview: PracticeInterview }) {
  const go = useNav((s) => s.go);
  const sid = interview.session_id;
  // POST is idempotent: it returns the stored review if one exists.
  const review = useQuery({
    queryKey: ["review", sid],
    queryFn: () => api.createReview(sid),
    staleTime: Infinity,
    retry: false,
  });
  const exportReport = useMutation({
    mutationFn: async (format: "md" | "json") => {
      const blob = await api.exportPractice(sid, format);
      saveBlob(blob, `jugaad-practice-${sid.slice(0, 8)}.${format}`);
    },
  });

  if (review.isLoading) return <Spinner label="Preparing review" />;
  if (review.isError || !review.data) {
    return <Banner title="Review unavailable">{describeError(review.error)}</Banner>;
  }
  const r = review.data;
  const s = r.summary;
  return (
    <div>
      <PageHeader
        title={`Review · ${trackLabel(interview.config.track)} mock interview`}
        description="Rule-based: shows which rubric points have matching phrases in your own words, with quotes. It does not grade correctness or judge you as a person."
        actions={
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => exportReport.mutate("md")} disabled={exportReport.isPending}>
              <Download className="h-4 w-4" aria-hidden /> Export Markdown
            </Button>
            <Button onClick={() => exportReport.mutate("json")} disabled={exportReport.isPending}>
              <Download className="h-4 w-4" aria-hidden /> Export JSON
            </Button>
            <Button variant="primary" onClick={() => go({ name: "practice" })}>
              <RotateCcw className="h-4 w-4" aria-hidden /> Practise again
            </Button>
          </div>
        }
      />
      {exportReport.isError ? (
        <div className="mb-4">
          <Banner title="Export failed">{describeError(exportReport.error)}</Banner>
        </div>
      ) : null}
      <Card className="mb-6 p-5">
        <h2 className="sr-only">Summary</h2>
        <dl className="grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
          <div>
            <dt className="text-muted">Answered</dt>
            <dd className="text-lg font-semibold">
              {s.answered} of {s.questions_total}
            </dd>
          </div>
          <div>
            <dt className="text-muted">Rubric points with evidence</dt>
            <dd className="text-lg font-semibold">
              {s.dimensions_observed} of {s.dimensions_assessed}
            </dd>
          </div>
          <div>
            <dt className="text-muted">Hints / follow-ups</dt>
            <dd className="text-lg font-semibold">
              {s.hints_used} / {s.follow_ups_asked}
            </dd>
          </div>
          <div>
            <dt className="text-muted">Filler per 100 words</dt>
            <dd className="text-lg font-semibold">{s.filler_per_100_words ?? "—"}</dd>
          </div>
          {s.pace_wpm !== null ? (
            <div>
              <dt className="text-muted">Approx. speaking pace</dt>
              <dd className="text-lg font-semibold">{s.pace_wpm} words/min</dd>
            </div>
          ) : null}
        </dl>
        <p className="mt-3 text-xs text-muted">
          Skipped {s.skipped} · not reached {s.not_reached} · {s.total_words} words in total ·
          rubric {r.rubric_version} · generated by rules
          {r.provider_mode === "mock" ? " (mock mode)" : ""}
        </p>
      </Card>
      <h2 className="mb-3 text-lg font-semibold">Questions</h2>
      <div className="space-y-4">
        {r.questions.map((q) => (
          <QuestionReview key={q.index} q={q} />
        ))}
      </div>
      <Card className="mt-6 p-5">
        <h2 className="text-lg font-semibold">Study plan</h2>
        <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm">
          {r.study_plan.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ol>
      </Card>
      <Card className="mt-4 p-5">
        <h2 className="text-lg font-semibold">Limits of this review</h2>
        <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-muted">
          {r.uncertainty.map((u) => (
            <li key={u}>{u}</li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
