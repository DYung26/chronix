import {
  Bold,
  CheckSquare,
  ChevronDown,
  ChevronUp,
  Code,
  FileCode2,
  FileText,
  Image as ImageIcon,
  Italic,
  Link as LinkIcon,
  List,
  Loader2,
  MessageSquarePlus,
  Paperclip,
  Quote,
  Send,
  Upload,
  X,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
} from "react";
import { api } from "../api/client";
import type {
  IssueAttachment,
  IssueCategory,
  IssueItem,
  IssueQuote,
  IssueSessionRef,
  IssueUrgency,
  ProjectInfo,
  ToastMessage,
} from "../types";
import { RichMarkdown } from "./RichMarkdown";
import {
  SessionReferencePicker,
  SessionRefPill,
  sessionRefKey,
} from "./SessionReferencePicker";

const ISSUE_CATEGORIES: Array<{ value: IssueCategory; label: string }> = [
  { value: "error", label: "Error" },
  { value: "wrong_behavior", label: "Wrong Behavior" },
  { value: "ux_friction", label: "UX Friction" },
  { value: "slowness", label: "Slowness" },
  { value: "transient", label: "Transient" },
  { value: "stale_skill", label: "Stale Skill" },
  { value: "stale_agents_md", label: "Stale AGENTS.md" },
  { value: "other", label: "Other" },
];

const ISSUE_URGENCIES: Array<{ value: IssueUrgency; label: string }> = [
  { value: "petty", label: "Petty" },
  { value: "low", label: "Low" },
  { value: "medium", label: "Medium" },
  { value: "high", label: "High" },
  { value: "critical", label: "Critical" },
];

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

interface DraftAttachment {
  localId: string;
  fileName: string;
  isImage: boolean;
  progress: number;
  status: "uploading" | "ready" | "error";
  error?: string;
  attachment?: IssueAttachment;
}

interface FloatingRichComposerProps {
  projects: ProjectInfo[];
  expanded: boolean;
  onExpandedChange: (expanded: boolean) => void;
  quotes: IssueQuote[];
  onQuotesChange: (quotes: IssueQuote[]) => void;
  focusRequestId: number;
  onCreated: (issue: IssueItem, dispatched: boolean) => void;
  onToast: (kind: ToastMessage["kind"], title: string, detail?: string) => void;
}

type EditorMode = "write" | "preview" | "split";

function deriveTitle(explicitTitle: string, body: string): string {
  const cleanExplicit = explicitTitle.trim();
  if (cleanExplicit) return cleanExplicit;
  const firstNonEmpty = body
    .split(/\r?\n/)
    .map((l) => l.trim().replace(/^[#>*\-+`\s]+/, "").trim())
    .find(Boolean);
  if (!firstNonEmpty) return "";
  return firstNonEmpty.length > 100
    ? `${firstNonEmpty.slice(0, 97).trimEnd()}…`
    : firstNonEmpty;
}

export function FloatingRichComposer({
  projects,
  expanded,
  onExpandedChange,
  quotes,
  onQuotesChange,
  focusRequestId,
  onCreated,
  onToast,
}: FloatingRichComposerProps) {
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [project, setProject] = useState("");
  const [category, setCategory] = useState<IssueCategory>("other");
  const [urgency, setUrgency] = useState<IssueUrgency>("medium");
  const [editorMode, setEditorMode] = useState<EditorMode>("write");
  const [sessionRefs, setSessionRefs] = useState<IssueSessionRef[]>([]);
  const [attachments, setAttachments] = useState<DraftAttachment[]>([]);
  const [dragging, setDragging] = useState(false);
  const [submittingMode, setSubmittingMode] = useState<"queue" | "dispatch" | null>(null);

  const dragDepthRef = useRef(0);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const imageInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (focusRequestId > 0 && expanded) {
      window.setTimeout(() => {
        textareaRef.current?.focus();
      }, 60);
    }
  }, [focusRequestId, expanded]);

  const uploadFiles = useCallback(
    async (files: FileList | File[]) => {
      const list = Array.from(files);
      if (list.length === 0) return;
      if (!expanded) onExpandedChange(true);

      await Promise.all(
        list.map(async (file) => {
          const localId = `tmp-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
          const isImage = file.type.startsWith("image/");
          setAttachments((prev) => [
            ...prev,
            {
              localId,
              fileName: file.name || (isImage ? "pasted-image.png" : "attachment"),
              isImage,
              progress: 5,
              status: "uploading",
            },
          ]);

          try {
            const res = await api.uploadIssueAttachment(file, {
              onProgress: (pct) => {
                setAttachments((prev) =>
                  prev.map((a) => (a.localId === localId ? { ...a, progress: pct } : a))
                );
              },
            });
            setAttachments((prev) =>
              prev.map((a) =>
                a.localId === localId
                  ? {
                      ...a,
                      status: "ready",
                      progress: 100,
                      fileName: res.attachment.filename,
                      isImage: res.attachment.is_image,
                      attachment: res.attachment,
                    }
                  : a
              )
            );
          } catch (err) {
            const message = err instanceof Error ? err.message : String(err);
            setAttachments((prev) =>
              prev.map((a) =>
                a.localId === localId ? { ...a, status: "error", error: message } : a
              )
            );
            onToast("error", `Failed to upload ${file.name || "file"}`, message);
          }
        })
      );
    },
    [expanded, onExpandedChange, onToast]
  );

  const removeAttachment = async (item: DraftAttachment) => {
    setAttachments((prev) => prev.filter((a) => a.localId !== item.localId));
    if (item.attachment) {
      try {
        await api.deleteIssueAttachment(item.attachment.id);
      } catch (err) {
        onToast(
          "warning",
          "Could not delete draft attachment from server",
          err instanceof Error ? err.message : String(err)
        );
      }
    }
  };

  const handlePaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    const imageFiles: File[] = [];
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      if (it.kind === "file" && it.type.startsWith("image/")) {
        const f = it.getAsFile();
        if (f) {
          const ext = f.type.split("/")[1]?.replace(/[^a-z0-9]/gi, "") || "png";
          const named = new File([f], `paste-${Date.now()}.${ext}`, { type: f.type });
          imageFiles.push(named);
        }
      }
    }
    if (imageFiles.length > 0) {
      e.preventDefault();
      void uploadFiles(imageFiles);
    }
  };

  const handleDragEnter = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    dragDepthRef.current += 1;
    if (e.dataTransfer?.types?.includes("Files")) {
      setDragging(true);
    }
  };

  const handleDragOver = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
  };

  const handleDragLeave = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
    if (dragDepthRef.current === 0) {
      setDragging(false);
    }
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    dragDepthRef.current = 0;
    setDragging(false);
    if (e.dataTransfer?.files && e.dataTransfer.files.length > 0) {
      void uploadFiles(e.dataTransfer.files);
    }
  };

  const applyFormat = (
    kind:
      | "bold"
      | "italic"
      | "code"
      | "codeblock"
      | "ul"
      | "checklist"
      | "quote"
      | "link"
  ) => {
    const el = textareaRef.current;
    const start = el ? el.selectionStart : body.length;
    const end = el ? el.selectionEnd : body.length;
    const selected = body.slice(start, end);

    let insert = "";
    let selectStart = start;
    let selectEnd = start;

    switch (kind) {
      case "bold": {
        const inner = selected || "bold text";
        insert = `**${inner}**`;
        selectStart = start + 2;
        selectEnd = selectStart + inner.length;
        break;
      }
      case "italic": {
        const inner = selected || "italic text";
        insert = `*${inner}*`;
        selectStart = start + 1;
        selectEnd = selectStart + inner.length;
        break;
      }
      case "code": {
        const inner = selected || "code";
        insert = `\`${inner}\``;
        selectStart = start + 1;
        selectEnd = selectStart + inner.length;
        break;
      }
      case "codeblock": {
        const inner = selected || "// code here";
        const prefix = start > 0 && body[start - 1] !== "\n" ? "\n" : "";
        insert = `${prefix}\`\`\`\n${inner}\n\`\`\`\n`;
        selectStart = start + prefix.length + 4;
        selectEnd = selectStart + inner.length;
        break;
      }
      case "ul": {
        const lines = (selected || "List item").split("\n").map((l) => `- ${l}`);
        insert = lines.join("\n");
        selectStart = start;
        selectEnd = start + insert.length;
        break;
      }
      case "checklist": {
        const lines = (selected || "Task item").split("\n").map((l) => `- [ ] ${l}`);
        insert = lines.join("\n");
        selectStart = start;
        selectEnd = start + insert.length;
        break;
      }
      case "quote": {
        const lines = (selected || "Quoted text").split("\n").map((l) => `> ${l}`);
        insert = lines.join("\n");
        selectStart = start;
        selectEnd = start + insert.length;
        break;
      }
      case "link": {
        const label = selected || "link text";
        insert = `[${label}](https://)`;
        selectStart = start + label.length + 3;
        selectEnd = selectStart + "https://".length;
        break;
      }
    }

    const next = body.slice(0, start) + insert + body.slice(end);
    setBody(next);
    if (editorMode === "preview") setEditorMode("write");

    window.setTimeout(() => {
      const target = textareaRef.current;
      if (target) {
        target.focus();
        target.setSelectionRange(selectStart, selectEnd);
      }
    }, 0);
  };

  const hasUploading = attachments.some((a) => a.status === "uploading");
  const readyAttachments = attachments.filter(
    (a): a is DraftAttachment & { attachment: IssueAttachment } =>
      a.status === "ready" && Boolean(a.attachment)
  );
  const canSubmit =
    !submittingMode &&
    !hasUploading &&
    Boolean(title.trim() || body.trim() || quotes.length > 0 || readyAttachments.length > 0);

  const handleSubmit = async (dispatchNow: boolean) => {
    if (!canSubmit) return;
    const resolvedTitle =
      deriveTitle(title, body) ||
      (quotes[0]?.text ? `Re: ${quotes[0].text.slice(0, 72)}` : "New issue");

    setSubmittingMode(dispatchNow ? "dispatch" : "queue");
    try {
      const res = await api.createIssue({
        title: resolvedTitle,
        details: body.trim() || undefined,
        project: project || undefined,
        category,
        urgency,
        quotes: quotes.length > 0 ? quotes : undefined,
        session_refs: sessionRefs.length > 0 ? sessionRefs : undefined,
        attachment_ids:
          readyAttachments.length > 0
            ? readyAttachments.map((a) => a.attachment.id)
            : undefined,
        dispatch_now: dispatchNow,
        deduplicate: false,
        actor: "user",
      });

      const issue = res.issue;
      const dispatchInfo = res.dispatch;
      if (dispatchNow) {
        if (dispatchInfo?.ok) {
          onToast(
            "success",
            `Sent ${issue.id} to Supervisor`,
            "Saved once in Issue Ledger and dispatched immediately."
          );
        } else {
          onToast(
            "warning",
            `Saved ${issue.id} in Ledger (Supervisor offline)`,
            dispatchInfo?.error || "Issue is queued for the next Supervisor tick."
          );
        }
      } else {
        onToast(
          "success",
          `Queued ${issue.id} in Issue Ledger`,
          "Will be picked up on the next periodic Supervisor tick."
        );
      }

      // Reset composer state
      setTitle("");
      setBody("");
      onQuotesChange([]);
      setSessionRefs([]);
      setAttachments([]);
      setEditorMode("write");
      onCreated(issue, Boolean(dispatchNow && dispatchInfo?.ok));
    } catch (err) {
      onToast(
        "error",
        "Could not create issue",
        err instanceof Error ? err.message : String(err)
      );
    } finally {
      setSubmittingMode(null);
    }
  };

  const pendingCount = quotes.length + sessionRefs.length + attachments.length;

  return (
    <div className="pointer-events-none absolute inset-x-0 bottom-3 z-30 flex justify-center px-3 sm:px-5">
      <div
        onDragEnter={handleDragEnter}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        className="pointer-events-auto relative w-full max-w-4xl rounded-2xl border backdrop-blur-xl transition-all duration-200"
        style={{
          backgroundColor: "color-mix(in srgb, var(--bg-elevated) 90%, transparent)",
          borderColor: dragging ? "var(--primary)" : "var(--border-strong)",
          boxShadow: "var(--shadow-modal)",
        }}
      >
        {/* Drag-and-drop overlay */}
        {dragging && (
          <div
            className="absolute inset-0 z-40 flex flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed backdrop-blur-xs"
            style={{
              backgroundColor: "var(--primary-soft)",
              borderColor: "var(--primary)",
              color: "var(--primary)",
            }}
          >
            <Upload className="h-6 w-6" />
            <span className="text-xs font-semibold">Drop files or images to attach</span>
          </div>
        )}

        {/* Hidden file pickers */}
        <input
          ref={fileInputRef}
          type="file"
          multiple
          className="hidden"
          onChange={(e) => {
            if (e.target.files) void uploadFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <input
          ref={imageInputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif"
          multiple
          className="hidden"
          onChange={(e) => {
            if (e.target.files) void uploadFiles(e.target.files);
            e.target.value = "";
          }}
        />

        {/* Collapsed compact pill bar */}
        {!expanded ? (
          <div className="flex items-center justify-between gap-3 px-3.5 py-2.5">
            <button
              type="button"
              onClick={() => {
                onExpandedChange(true);
                window.setTimeout(() => textareaRef.current?.focus(), 60);
              }}
              className="flex min-w-0 flex-1 items-center gap-2.5 text-left cursor-pointer"
            >
              <span
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg"
                style={{
                  backgroundColor: "var(--primary-soft)",
                  color: "var(--primary)",
                  border: "1px solid var(--primary-border)",
                }}
              >
                <MessageSquarePlus className="h-3.5 w-3.5" />
              </span>
              <span
                className="truncate text-xs font-medium"
                style={{ color: "var(--ink-secondary)" }}
              >
                {title || body
                  ? `Draft: ${deriveTitle(title, body)}`
                  : "Log an issue, paste a screenshot, or quote a card…"}
              </span>
              {pendingCount > 0 && (
                <span
                  className="shrink-0 rounded-full px-2 py-0.5 font-mono-tabular text-[10px] font-semibold"
                  style={{
                    backgroundColor: "var(--secondary-soft)",
                    color: "var(--secondary)",
                  }}
                >
                  {pendingCount} attached
                </span>
              )}
            </button>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => {
                  onExpandedChange(true);
                  imageInputRef.current?.click();
                }}
                className="rounded-lg border p-1.5 hover:bg-[var(--bg-hover)] cursor-pointer"
                style={{
                  borderColor: "var(--border-subtle)",
                  color: "var(--ink-secondary)",
                }}
                title="Attach image"
              >
                <ImageIcon className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => onExpandedChange(true)}
                className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11.5px] font-semibold cursor-pointer"
                style={{
                  backgroundColor: "var(--primary)",
                  color: "#111214",
                }}
              >
                <ChevronUp className="h-3.5 w-3.5" />
                <span>Compose</span>
              </button>
            </div>
          </div>
        ) : (
          /* Expanded rich composer card */
          <div className="flex flex-col">
            {/* Compact header & metadata row */}
            <div
              className="flex flex-wrap items-center gap-2 border-b px-3 py-2"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Title (optional — derived from first line)"
                className="min-w-[180px] flex-1 bg-transparent px-1 py-1 text-xs font-medium outline-none placeholder:text-[var(--ink-muted)]"
                style={{ color: "var(--ink-primary)" }}
              />

              <select
                value={project}
                onChange={(e) => setProject(e.target.value)}
                aria-label="Project"
                className="rounded-lg border px-2 py-1 text-[11px] outline-none focus:border-[var(--primary)]"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-default)",
                  color: "var(--ink-secondary)",
                }}
              >
                <option value="">No project</option>
                {projects.map((p) => (
                  <option key={p.name} value={p.name}>
                    {p.name}
                  </option>
                ))}
              </select>

              <select
                value={category}
                onChange={(e) => setCategory(e.target.value as IssueCategory)}
                aria-label="Category"
                className="rounded-lg border px-2 py-1 text-[11px] outline-none focus:border-[var(--primary)]"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-default)",
                  color: "var(--ink-secondary)",
                }}
              >
                {ISSUE_CATEGORIES.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>

              <select
                value={urgency}
                onChange={(e) => setUrgency(e.target.value as IssueUrgency)}
                aria-label="Urgency"
                className="rounded-lg border px-2 py-1 text-[11px] outline-none focus:border-[var(--primary)]"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-default)",
                  color: "var(--ink-secondary)",
                }}
              >
                {ISSUE_URGENCIES.map((u) => (
                  <option key={u.value} value={u.value}>
                    {u.label}
                  </option>
                ))}
              </select>

              <button
                type="button"
                onClick={() => onExpandedChange(false)}
                className="rounded-md p-1 hover:bg-[var(--bg-hover)] cursor-pointer"
                style={{ color: "var(--ink-muted)" }}
                title="Collapse composer"
                aria-label="Collapse composer"
              >
                <ChevronDown className="h-4 w-4" />
              </button>
            </div>

            {/* Formatting toolbar + Write / Preview / Split toggle */}
            <div
              className="flex flex-wrap items-center justify-between gap-2 border-b px-3 py-1.5"
              style={{
                backgroundColor: "color-mix(in srgb, var(--bg-surface) 75%, transparent)",
                borderColor: "var(--border-subtle)",
              }}
            >
              <div className="flex flex-wrap items-center gap-0.5">
                {(
                  [
                    { id: "bold", icon: Bold, title: "Bold" },
                    { id: "italic", icon: Italic, title: "Italic" },
                    { id: "code", icon: Code, title: "Inline code" },
                    { id: "codeblock", icon: FileCode2, title: "Code block" },
                    { id: "ul", icon: List, title: "Bullet list" },
                    { id: "checklist", icon: CheckSquare, title: "Checklist" },
                    { id: "quote", icon: Quote, title: "Quote" },
                    { id: "link", icon: LinkIcon, title: "Insert link" },
                  ] as const
                ).map((tool) => {
                  const Icon = tool.icon;
                  return (
                    <button
                      key={tool.id}
                      type="button"
                      onClick={() => applyFormat(tool.id)}
                      title={tool.title}
                      className="rounded-md p-1.5 transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      <Icon className="h-3.5 w-3.5" />
                    </button>
                  );
                })}
              </div>

              <div
                className="inline-flex rounded-lg border p-0.5 text-[10.5px]"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-subtle)",
                }}
                role="tablist"
                aria-label="Composer mode"
              >
                {(
                  [
                    { id: "write", label: "Write" },
                    { id: "preview", label: "Preview" },
                    { id: "split", label: "Split" },
                  ] as const
                ).map((m) => {
                  const active = editorMode === m.id;
                  return (
                    <button
                      key={m.id}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      onClick={() => setEditorMode(m.id)}
                      className="rounded-md px-2 py-0.5 font-medium transition-colors cursor-pointer"
                      style={{
                        backgroundColor: active ? "var(--bg-hover)" : "transparent",
                        color: active ? "var(--ink-primary)" : "var(--ink-muted)",
                      }}
                    >
                      {m.label}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Quote Chips */}
            {quotes.length > 0 && (
              <div
                className="space-y-1.5 border-b px-3 py-2"
                style={{ borderColor: "var(--border-subtle)" }}
              >
                {quotes.map((q, idx) => (
                  <div
                    key={`${q.source_ref || "quote"}-${idx}`}
                    className="flex items-start gap-2 rounded-lg border-l-2 px-2.5 py-1.5 text-[11.5px]"
                    style={{
                      backgroundColor: "var(--primary-soft)",
                      borderLeftColor: "var(--primary)",
                    }}
                  >
                    <Quote
                      className="mt-0.5 h-3 w-3 shrink-0"
                      style={{ color: "var(--primary)" }}
                    />
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-center gap-2">
                        {q.source_ref && (
                          <span
                            className="rounded px-1.5 py-0.5 font-mono-tabular text-[9.5px] font-semibold"
                            style={{
                              backgroundColor: "var(--bg-elevated)",
                              color: "var(--primary)",
                            }}
                          >
                            {q.source_ref}
                          </span>
                        )}
                        <span
                          className="line-clamp-2 italic"
                          style={{ color: "var(--ink-primary)" }}
                        >
                          “{q.text}”
                        </span>
                      </div>
                      <input
                        type="text"
                        value={q.note || ""}
                        onChange={(e) => {
                          const val = e.target.value;
                          onQuotesChange(
                            quotes.map((item, i) =>
                              i === idx ? { ...item, note: val } : item
                            )
                          );
                        }}
                        placeholder="Optional note on this quote…"
                        className="w-full bg-transparent text-[11px] outline-none placeholder:text-[var(--ink-muted)]"
                        style={{ color: "var(--ink-secondary)" }}
                      />
                    </div>
                    <button
                      type="button"
                      onClick={() => onQuotesChange(quotes.filter((_, i) => i !== idx))}
                      className="rounded p-0.5 opacity-60 hover:opacity-100 cursor-pointer"
                      aria-label="Remove quote"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            {/* Editor / Preview / Split body */}
            <div
              className={`grid ${
                editorMode === "split" ? "grid-cols-1 sm:grid-cols-2 divide-y sm:divide-y-0 sm:divide-x" : "grid-cols-1"
              }`}
              style={{ borderColor: "var(--border-subtle)" }}
            >
              {editorMode !== "preview" && (
                <textarea
                  ref={textareaRef}
                  value={body}
                  onChange={(e) => setBody(e.target.value)}
                  onPaste={handlePaste}
                  onKeyDown={(e) => {
                    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                      e.preventDefault();
                      void handleSubmit(e.shiftKey);
                    }
                  }}
                  rows={4}
                  placeholder="Write details in Markdown… paste screenshots or drop files anywhere here."
                  className="max-h-56 min-h-[96px] w-full resize-y bg-transparent px-3.5 py-2.5 text-[13px] leading-relaxed outline-none placeholder:text-[var(--ink-muted)]"
                  style={{ color: "var(--ink-primary)" }}
                />
              )}

              {editorMode !== "write" && (
                <div
                  className="max-h-56 min-h-[96px] overflow-y-auto px-3.5 py-2.5"
                  style={{
                    backgroundColor: "color-mix(in srgb, var(--bg-input) 60%, transparent)",
                  }}
                >
                  {body.trim() ? (
                    <RichMarkdown content={body} compact />
                  ) : (
                    <p
                      className="text-xs italic"
                      style={{ color: "var(--ink-muted)" }}
                    >
                      Nothing to preview yet…
                    </p>
                  )}
                </div>
              )}
            </div>

            {/* Draft Attachments & Selected Session Pills */}
            {(attachments.length > 0 || sessionRefs.length > 0) && (
              <div
                className="flex flex-wrap items-center gap-2 border-t px-3 py-2"
                style={{ borderColor: "var(--border-subtle)" }}
              >
                {attachments.map((item) => (
                  <div
                    key={item.localId}
                    className="group relative flex items-center gap-2 rounded-lg border px-2 py-1 text-[11px]"
                    style={{
                      backgroundColor: "var(--bg-surface)",
                      borderColor:
                        item.status === "error"
                          ? "var(--danger-border)"
                          : "var(--border-default)",
                    }}
                  >
                    {item.isImage && item.attachment ? (
                      <img
                        src={item.attachment.url}
                        alt={item.fileName}
                        className="h-8 w-8 rounded object-cover"
                      />
                    ) : (
                      <FileText
                        className="h-4 w-4 shrink-0"
                        style={{
                          color:
                            item.status === "error"
                              ? "var(--danger)"
                              : "var(--ink-secondary)",
                        }}
                      />
                    )}
                    <div className="min-w-0 max-w-[160px]">
                      <div className="truncate font-medium" style={{ color: "var(--ink-primary)" }}>
                        {item.fileName}
                      </div>
                      {item.status === "uploading" && (
                        <div className="mt-1 h-1 w-24 overflow-hidden rounded-full bg-black/20">
                          <div
                            className="h-full transition-all"
                            style={{
                              width: `${item.progress}%`,
                              backgroundColor: "var(--primary)",
                            }}
                          />
                        </div>
                      )}
                      {item.status === "ready" && item.attachment && (
                        <div
                          className="font-mono-tabular text-[9.5px]"
                          style={{ color: "var(--ink-muted)" }}
                        >
                          {formatBytes(item.attachment.size_bytes)}
                        </div>
                      )}
                      {item.status === "error" && (
                        <div
                          className="truncate text-[9.5px]"
                          style={{ color: "var(--danger)" }}
                        >
                          {item.error || "Upload failed"}
                        </div>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => void removeAttachment(item)}
                      className="rounded-full p-0.5 opacity-60 hover:bg-[var(--bg-hover)] hover:opacity-100 cursor-pointer"
                      aria-label={`Remove ${item.fileName}`}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}

                {sessionRefs.map((ref) => {
                  const key = sessionRefKey(ref);
                  return (
                    <SessionRefPill
                      key={key}
                      sessionRef={ref}
                      onRemove={() =>
                        setSessionRefs((prev) =>
                          prev.filter((r) => sessionRefKey(r) !== key)
                        )
                      }
                    />
                  );
                })}
              </div>
            )}

            {/* Footer actions */}
            <div
              className="flex flex-wrap items-center justify-between gap-2 border-t px-3 py-2"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  className="inline-flex items-center gap-1 rounded-lg border px-2 py-1.5 text-[11.5px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
                  style={{
                    backgroundColor: "var(--bg-surface)",
                    borderColor: "var(--border-default)",
                    color: "var(--ink-secondary)",
                  }}
                  title="Attach file"
                >
                  <Paperclip className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">File</span>
                </button>
                <button
                  type="button"
                  onClick={() => imageInputRef.current?.click()}
                  className="inline-flex items-center gap-1 rounded-lg border px-2 py-1.5 text-[11.5px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
                  style={{
                    backgroundColor: "var(--bg-surface)",
                    borderColor: "var(--border-default)",
                    color: "var(--ink-secondary)",
                  }}
                  title="Attach image"
                >
                  <ImageIcon className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Image</span>
                </button>

                <SessionReferencePicker
                  selected={sessionRefs}
                  onChange={setSessionRefs}
                />
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <span
                  className="hidden font-mono-tabular text-[10px] md:inline"
                  style={{ color: "var(--ink-muted)" }}
                >
                  ⌘↵ Queue · ⇧⌘↵ Send
                </span>

                <button
                  type="button"
                  disabled={!canSubmit}
                  onClick={() => void handleSubmit(false)}
                  className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-45 cursor-pointer"
                  style={{
                    backgroundColor: "var(--bg-surface)",
                    borderColor: "var(--border-default)",
                    color: "var(--ink-primary)",
                  }}
                  title="Save to Issue Ledger for the next periodic Supervisor tick (Cmd/Ctrl+Enter)"
                >
                  {submittingMode === "queue" && (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  )}
                  <span>Queue in Ledger</span>
                </button>

                <button
                  type="button"
                  disabled={!canSubmit}
                  onClick={() => void handleSubmit(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition-all hover:brightness-110 disabled:opacity-45 cursor-pointer"
                  style={{
                    backgroundColor: "var(--primary)",
                    color: "#111214",
                  }}
                  title="Save once in Ledger and dispatch immediately to Supervisor (Cmd/Ctrl+Shift+Enter)"
                >
                  {submittingMode === "dispatch" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Send className="h-3.5 w-3.5" />
                  )}
                  <span>Send to Supervisor Now</span>
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
