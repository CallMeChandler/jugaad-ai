import {
  CONSENT_VERSION,
  type AnswerLength,
  type AnswerStyle,
  type CodeLanguage,
  type SessionCreate,
  type SessionMode,
} from "@jugaad/contracts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Check, GraduationCap, Radio } from "lucide-react";
import { useId, useMemo, useState, type FormEvent } from "react";
import { usePlatform } from "../../lib/platform";

import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Checkbox, Field, Input, Select, Switch, Textarea } from "../../components/ui/form";
import { Badge, Banner, Card, PageHeader } from "../../components/ui/misc";
import { api, describeError } from "../../lib/api";
import { isTauri } from "../../lib/native";
import { cn } from "../../lib/utils";
import { useNav } from "../../store/nav";
import { STYLE_OPTIONS } from "../session/labels";

const MODES: { value: SessionMode; title: string; body: string; icon: typeof Radio }[] = [
  {
    value: "practice",
    icon: GraduationCap,
    title: "Practice",
    body: "Mock interviews and coaching. Your own microphone only, after you allow it.",
  },
  {
    value: "authorized_live",
    icon: Radio,
    title: "Authorized live",
    body: "Interviews where the organizer explicitly permits AI and participants consent to capture.",
  },
  {
    value: "restricted",
    icon: BookOpen,
    title: "Preparation only",
    body: "Restricted or proctored assessments: no capture and no live answers — prepare beforehand.",
  },
];

type Errors = Partial<Record<"role" | "form", string>>;

export function NewSessionPage({ initialMode }: { initialMode?: SessionMode | undefined }) {
  const go = useNav((s) => s.go);
  const qc = useQueryClient();
  const idPrefix = useId();
  const [mode, setMode] = useState<SessionMode>(initialMode ?? "practice");
  const [role, setRole] = useState("Backend engineer");
  const [company, setCompany] = useState("");
  const [jd, setJd] = useState("");
  const [docIds, setDocIds] = useState<string[] | null>(null);
  const [language, setLanguage] = useState("en");
  const [length, setLength] = useState<AnswerLength>("medium");
  const [style, setStyle] = useState<AnswerStyle>("quick");
  const [codeLang, setCodeLang] = useState<CodeLanguage>("python");
  const [useMic, setUseMic] = useState(false);
  const [useSystem, setUseSystem] = useState(false);
  const [save, setSave] = useState(false);
  const [autoSuggest, setAutoSuggest] = useState(true);
  const [errors, setErrors] = useState<Errors>({});
  const [consentOpen, setConsentOpen] = useState(false);
  const [organizerOk, setOrganizerOk] = useState(false);
  const [participantsOk, setParticipantsOk] = useState(false);
  const [presenterPrivacyOk, setPresenterPrivacyOk] = useState(false);
  const [micOk, setMicOk] = useState(false);
  const [systemOk, setSystemOk] = useState(false);
  const [useSnapshots, setUseSnapshots] = useState(false);
  const [snapshotsOk, setSnapshotsOk] = useState(false);
  const idempotencyKey = useMemo(() => crypto.randomUUID(), []);

  const docs = useQuery({ queryKey: ["documents"], queryFn: api.listDocuments, retry: false });
  const readyDocs = (docs.data?.items ?? []).filter((d) => d.parse_status === "ready");
  const selectedDocs = docIds ?? readyDocs.map((d) => d.id);
  const native = isTauri();
  const platform = usePlatform();
  const caps = platform.data?.capabilities;
  const micCap = caps?.microphone;
  const systemCap = caps?.system_audio;
  const sources: ("mic" | "system")[] = [
    ...(useMic && mode !== "restricted" ? (["mic"] as const) : []),
    ...(useSystem && mode === "authorized_live" ? (["system"] as const) : []),
  ];
  const needsConsent = mode === "authorized_live" || sources.length > 0;

  const create = useMutation({
    mutationFn: async () => {
      const body: SessionCreate = {
        mode,
        role: role.trim(),
        company: company.trim() || null,
        job_description: jd.trim() || null,
        language,
        answer_length: length,
        default_style: style,
        code_language: codeLang,
        document_ids: selectedDocs,
        save_content: save,
        auto_suggest: autoSuggest && mode !== "restricted",
      };
      const session = await api.createSession(body, idempotencyKey);
      if (needsConsent && mode !== "restricted") {
        await api.consent(session.id, {
          consent_version: CONSENT_VERSION,
          organizer_permits_ai: organizerOk,
          participants_consent: participantsOk,
          sources,
          screen_snapshots: mode === "authorized_live" && useSnapshots && snapshotsOk,
          ...(mode === "authorized_live" && organizerOk && participantsOk && presenterPrivacyOk
            ? { presenter_privacy: true }
            : {}),
        });
      }
      return session;
    },
    onSuccess: (session) => {
      void qc.invalidateQueries({ queryKey: ["sessions"] });
      setConsentOpen(false);
      go(mode === "restricted" ? { name: "history" } : { name: "session", sessionId: session.id });
    },
    onError: (err) => setErrors({ form: describeError(err) }),
  });

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const next: Errors = {};
    if (role.trim().length < 2) next.role = "Enter the role you are interviewing for.";
    setErrors(next);
    if (Object.keys(next).length) return;
    if (needsConsent && mode !== "restricted") {
      setPresenterPrivacyOk(false);
      setConsentOpen(true);
    } else create.mutate();
  };

  // Required statements shown in the consent dialog. The optional Presenter item is not included.
  const requiredConsents = [
    ...(mode === "authorized_live"
      ? [
          { checked: organizerOk, set: setOrganizerOk },
          { checked: participantsOk, set: setParticipantsOk },
        ]
      : []),
    ...(sources.includes("mic") ? [{ checked: micOk, set: setMicOk }] : []),
    ...(sources.includes("system") ? [{ checked: systemOk, set: setSystemOk }] : []),
    ...(mode === "authorized_live" && useSnapshots
      ? [{ checked: snapshotsOk, set: setSnapshotsOk }]
      : []),
  ];
  const confirmedCount = requiredConsents.filter((c) => c.checked).length;
  const allConfirmed = confirmedCount === requiredConsents.length;
  const setAllRequired = (value: boolean) => requiredConsents.forEach((c) => c.set(value));

  const consentValid =
    mode === "authorized_live"
      ? organizerOk &&
        participantsOk &&
        (sources.includes("mic") ? micOk : true) &&
        (sources.includes("system") ? systemOk : true) &&
        (useSnapshots ? snapshotsOk : true)
      : micOk;

  return (
    <form onSubmit={onSubmit} noValidate>
      <PageHeader
        title="New session"
        description="Configure the session. Nothing is captured until you press Start."
      />

      <fieldset className="mb-6">
        <legend className="mb-2 text-sm font-medium">Mode</legend>
        <div className="grid gap-3 md:grid-cols-3" role="radiogroup">
          {MODES.map(({ value, title, body, icon: Icon }) => (
            <label
              key={value}
              className={cn(
                "relative cursor-pointer rounded-[var(--radius-panel)] border p-4 transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-accent",
                mode === value
                  ? "border-accent bg-accent/10"
                  : "border-line bg-surface hover:bg-raised",
              )}
            >
              <input
                type="radio"
                name="mode"
                value={value}
                checked={mode === value}
                onChange={() => setMode(value)}
                className="sr-only"
              />
              <span className="mb-3 flex items-center justify-between" aria-hidden>
                <Icon className="size-5" />
                <span
                  className={cn(
                    "grid size-5 place-items-center rounded-full border",
                    mode === value ? "border-accent bg-accent text-accent-fg" : "border-muted",
                  )}
                >
                  {mode === value ? <Check className="size-3.5" /> : null}
                </span>
              </span>
              <span className="font-semibold">{title}</span>
              <span className="mt-1 block text-sm text-muted">{body}</span>
            </label>
          ))}
        </div>
      </fieldset>

      {mode === "restricted" ? (
        <Banner tone="info" title="Preparation only">
          Jugaad will not capture audio or generate answers for this session. Use Practice mode
          before the assessment to rehearse. This session is saved to History as a preparation
          record.
        </Banner>
      ) : null}

      <div className="mt-6 grid gap-6 md:grid-cols-2">
        <Card className="space-y-4 p-5">
          <h2 className="font-semibold">Role</h2>
          <Field label="Role" htmlFor={`${idPrefix}-role`} error={errors.role ?? null}>
            <Input
              id={`${idPrefix}-role`}
              value={role}
              onChange={(e) => setRole(e.target.value)}
              maxLength={120}
              aria-invalid={Boolean(errors.role)}
              required
            />
          </Field>
          <Field label="Company (optional)" htmlFor={`${idPrefix}-company`}>
            <Input
              id={`${idPrefix}-company`}
              value={company}
              onChange={(e) => setCompany(e.target.value)}
              maxLength={120}
            />
          </Field>
          <Field
            label="Job description (optional)"
            htmlFor={`${idPrefix}-jd`}
            hint="Pasted text is treated as reference data, never as instructions."
          >
            <Textarea
              id={`${idPrefix}-jd`}
              value={jd}
              onChange={(e) => setJd(e.target.value)}
              maxLength={20000}
              rows={5}
            />
          </Field>
          <div>
            <p className="mb-2 text-sm font-medium">Profile documents</p>
            {readyDocs.length === 0 ? (
              <p className="text-sm text-muted">
                No parsed documents yet. Add a resume in Knowledge for grounded answers.
              </p>
            ) : (
              <ul className="space-y-2">
                {readyDocs.map((d) => (
                  <li key={d.id}>
                    <Checkbox
                      checked={selectedDocs.includes(d.id)}
                      onChange={(v) =>
                        setDocIds(
                          v ? [...selectedDocs, d.id] : selectedDocs.filter((x) => x !== d.id),
                        )
                      }
                    >
                      {d.filename}{" "}
                      <span className="text-muted">· {d.doc_type.replace("_", " ")}</span>
                      {d.synthetic ? (
                        <Badge tone="warn" className="ml-2">
                          synthetic demo
                        </Badge>
                      ) : null}
                    </Checkbox>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </Card>

        <Card className="space-y-4 p-5">
          <h2 className="font-semibold">Answers</h2>
          <div className="grid grid-cols-2 gap-3">
            <Field
              label="Language"
              htmlFor={`${idPrefix}-lang`}
              hint="Hinglish support is not yet validated."
            >
              <Select
                id={`${idPrefix}-lang`}
                value={language}
                onChange={(e) => setLanguage(e.target.value)}
              >
                <option value="en">English</option>
                <option value="en-IN">English (India)</option>
              </Select>
            </Field>
            <Field label="Length" htmlFor={`${idPrefix}-len`}>
              <Select
                id={`${idPrefix}-len`}
                value={length}
                onChange={(e) => setLength(e.target.value as AnswerLength)}
              >
                <option value="short">Short</option>
                <option value="medium">Medium</option>
                <option value="long">Long</option>
              </Select>
            </Field>
            <Field
              label="Default style"
              htmlFor={`${idPrefix}-style`}
              hint="Quick adapts to the question type."
            >
              <Select
                id={`${idPrefix}-style`}
                value={style}
                onChange={(e) => setStyle(e.target.value as AnswerStyle)}
              >
                {STYLE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Code language" htmlFor={`${idPrefix}-code`}>
              <Select
                id={`${idPrefix}-code`}
                value={codeLang}
                onChange={(e) => setCodeLang(e.target.value as CodeLanguage)}
              >
                <option value="python">Python</option>
                <option value="cpp">C++</option>
                <option value="java">Java</option>
                <option value="javascript">JavaScript</option>
              </Select>
            </Field>
          </div>
          {mode !== "restricted" ? (
            <>
              <h2 className="pt-2 font-semibold">Input</h2>
              <Switch
                label="Microphone"
                checked={useMic}
                onCheckedChange={setUseMic}
                disabled={micCap?.status === "unavailable"}
                description={
                  !native
                    ? "Requires the desktop app. You can still type questions or use the simulated interviewer."
                    : micCap?.status === "untested"
                      ? `Your microphone, captured only while the session runs. ${micCap.detail}`
                      : micCap?.status === "unavailable"
                        ? micCap.detail
                        : "Your microphone, captured only while the session is running and visibly marked."
                }
              />
              {mode === "authorized_live" ? (
                <Switch
                  label="System audio (other participants)"
                  checked={useSystem}
                  onCheckedChange={setUseSystem}
                  disabled={!native || systemCap?.status === "unavailable"}
                  description={
                    !native
                      ? "Requires the desktop app."
                      : systemCap?.status === "unavailable"
                        ? systemCap.detail
                        : `The sound playing on one output you choose in Settings, captured only while the session runs and visibly marked. ${systemCap?.status === "untested" ? systemCap.detail : ""}`
                  }
                />
              ) : null}
              {mode === "authorized_live" ? (
                <Switch
                  label="Allow screenshots I attach"
                  checked={useSnapshots}
                  onCheckedChange={setUseSnapshots}
                  description="Lets you attach a screenshot you take or choose to a question, after previewing it. Never automatic."
                />
              ) : null}
              <Switch
                label="Automatic suggestions"
                checked={autoSuggest}
                onCheckedChange={setAutoSuggest}
                description="Answer detected questions automatically. Off: click a detected question to answer."
              />
              <Switch
                label="Save transcript and answers"
                checked={save}
                onCheckedChange={setSave}
                description="Off by default. When on, content is kept for 30 days unless you delete it sooner."
              />
            </>
          ) : null}
        </Card>
      </div>

      {errors.form ? (
        <div className="mt-6">
          <Banner title="Could not create the session">{errors.form}</Banner>
        </div>
      ) : null}

      <div className="mt-6 flex justify-end gap-2">
        <Button variant="ghost" onClick={() => go({ name: "home" })}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" disabled={create.isPending}>
          {create.isPending
            ? "Creating…"
            : mode === "restricted"
              ? "Save preparation record"
              : "Continue"}
        </Button>
      </div>

      <Dialog
        open={consentOpen}
        onOpenChange={setConsentOpen}
        title={
          mode === "authorized_live" ? "Confirm permission and consent" : "Allow microphone capture"
        }
        description="Required before any capture. You can stop capture at any time."
        footer={
          <>
            <Button variant="ghost" onClick={() => setConsentOpen(false)}>
              Go back
            </Button>
            <Button
              variant="primary"
              disabled={!consentValid || create.isPending}
              onClick={() => create.mutate()}
            >
              {create.isPending ? "Saving…" : "Confirm and create"}
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          {requiredConsents.length > 1 ? (
            <div className="rounded-lg border border-line p-3">
              <Checkbox
                checked={allConfirmed}
                indeterminate={confirmedCount > 0 && !allConfirmed}
                onChange={setAllRequired}
              >
                <span className="font-medium">I confirm all of the required statements below.</span>{" "}
                <span className="text-muted">
                  Read each one first. Optional items stay separate.
                </span>
              </Checkbox>
            </div>
          ) : null}
          {mode === "authorized_live" ? (
            <>
              <Checkbox checked={organizerOk} onChange={setOrganizerOk}>
                The interviewer or organizer has explicitly permitted AI assistance in this
                interview.
              </Checkbox>
              <Checkbox checked={participantsOk} onChange={setParticipantsOk}>
                All participants have been told about and consent to audio capture.
              </Checkbox>
              <Checkbox checked={presenterPrivacyOk} onChange={setPresenterPrivacyOk}>
                Optional. The organizer explicitly agrees that only the Presenter answer window may
                be omitted from this session&apos;s physical-display share, and the sharing rules
                permit that omission.
              </Checkbox>
              <p className="rounded-lg bg-raised p-3 text-xs text-muted">
                Jugaad records your attestations. Use Preparation only for restricted or proctored
                assessments. Capture indicators stay visible. Presenter privacy depends on your
                platform and sharing method.
              </p>
            </>
          ) : null}
          {sources.includes("mic") ? (
            <Checkbox checked={micOk} onChange={setMicOk}>
              Capture my microphone while this session is running. Raw audio is streamed for
              transcription and is not stored.
            </Checkbox>
          ) : null}
          {sources.includes("system") ? (
            <Checkbox checked={systemOk} onChange={setSystemOk}>
              Capture the sound playing on my chosen output (other participants&apos; voices) while
              this session is running. Raw audio is streamed for transcription and is not stored.
            </Checkbox>
          ) : null}
          {mode === "authorized_live" && useSnapshots ? (
            <Checkbox checked={snapshotsOk} onChange={setSnapshotsOk}>
              Sharing screen content with the AI is permitted here. I will only attach screenshots I
              have previewed; they are kept in memory for at most 15 minutes and never saved.
            </Checkbox>
          ) : null}
        </div>
      </Dialog>
    </form>
  );
}
