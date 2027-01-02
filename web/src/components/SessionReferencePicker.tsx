import {
  AlertTriangle,
  Archive,
  AtSign,
  Check,
  ExternalLink,
  Globe,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  Terminal,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import type { IssueSessionRef, SessionCatalogEntry } from "../types";
import { sanitizeUrl } from "./RichMarkdown";

export function formatRelativeTime(iso?: string): string {
  if (!iso) return "";
  const ts = new Date(iso).getTime();
  if (Number.isNaN(ts)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "just now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  if (diffSec < 604800) return `${Math.floor(diffSec / 86400)}d ago`;
  return new Date(ts).toLocaleDateString();
}

export function sessionRefKey(ref: IssueSessionRef): string {
  if (typeof ref === "string") return `s:${ref}`;
  return `d:${ref.ref_id || ref.session_id || JSON.stringify(ref)}`;
}

export function normalizeSessionRefDisplay(ref: IssueSessionRef): {
  key: string;
  title: string;
  channel: string;
  provider: string;
  lifecycle: string;
  url?: string;
} {
  if (typeof ref === "string") {
    return {
      key: sessionRefKey(ref),
      title: ref,
      channel: "",
      provider: "",
      lifecycle: "",
    };
  }
  const url = ref.url ? sanitizeUrl(ref.url) || undefined : undefined;
  return {
    key: sessionRefKey(ref),
    title: ref.title || ref.ref_id || ref.session_id || "Session",
    channel: (ref.channel || "").toLowerCase(),
    provider: (ref.provider || "").toLowerCase(),
    lifecycle: (ref.lifecycle || "").toLowerCase(),
    url,
  };
}

function providerStyle(provider: string): { label: string; color: string; bg: string } {
  const p = provider.toLowerCase();
  if (p.includes("chatgpt") || p.includes("openai")) {
    return { label: "ChatGPT", color: "#34d399", bg: "rgba(52,211,153,0.12)" };
  }
  if (p.includes("claude_web") || p.includes("claude-web")) {
    return { label: "Claude Web", color: "#e89b3c", bg: "rgba(232,155,60,0.12)" };
  }
  if (p.includes("claude")) {
    return { label: "Claude", color: "#e89b3c", bg: "rgba(232,155,60,0.12)" };
  }
  if (p.includes("agy") || p.includes("antigravity")) {
    return { label: "AGY", color: "#818cf8", bg: "rgba(129,140,248,0.14)" };
  }
  if (p.includes("codex")) {
    return { label: "Codex", color: "#38b2ac", bg: "rgba(56,178,172,0.14)" };
  }
  if (p.includes("opencode")) {
    return { label: "OpenCode", color: "#a78bfa", bg: "rgba(167,139,250,0.14)" };
  }
  if (p.includes("copilot")) {
    return { label: "Copilot", color: "#60a5fa", bg: "rgba(96,165,250,0.14)" };
  }
  if (p.includes("maestro")) {
    return { label: "Maestro", color: "#f59e0b", bg: "rgba(245,158,11,0.14)" };
  }
  return {
    label: provider ? provider.replace(/[_-]+/g, " ") : "Session",
    color: "var(--ink-secondary)",
    bg: "var(--bg-hover)",
  };
}

export function SessionRefPill({
  sessionRef,
  onRemove,
}: {
  sessionRef: IssueSessionRef;
  onRemove?: () => void;
}) {
  const info = normalizeSessionRefDisplay(sessionRef);
  const pStyle = providerStyle(info.provider);
  const isLive = info.lifecycle === "live";
  const isWeb = info.channel === "web";
  const isCli = info.channel === "cli";

  const inner = (
    <>
      {isWeb ? (
        <Globe className="h-3 w-3 shrink-0" style={{ color: pStyle.color }} />
      ) : isCli ? (
        <Terminal className="h-3 w-3 shrink-0" style={{ color: pStyle.color }} />
      ) : (
        <AtSign className="h-3 w-3 shrink-0" style={{ color: "var(--ink-muted)" }} />
      )}
      {isLive && (
        <span
          className="h-1.5 w-1.5 shrink-0 rounded-full animate-live-dot"
          style={{ backgroundColor: "var(--live)" }}
          title="Live session"
        />
      )}
      {info.lifecycle === "historical" && (
        <Archive
          className="h-2.5 w-2.5 shrink-0 opacity-65"
          style={{ color: "var(--ink-muted)" }}
          aria-label="Historical session"
        />
      )}
      {info.provider && (
        <span
          className="shrink-0 font-mono-tabular text-[10px] font-medium uppercase"
          style={{ color: pStyle.color }}
        >
          {pStyle.label}
        </span>
      )}
      <span
        className="max-w-[180px] truncate text-[11px]"
        style={{ color: "var(--ink-primary)" }}
        title={info.title}
      >
        {info.title}
      </span>
      {info.url && !onRemove && (
        <ExternalLink className="h-2.5 w-2.5 shrink-0 opacity-60" />
      )}
    </>
  );

  const sharedClass =
    "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 transition-colors";
  const sharedStyle = {
    backgroundColor: "var(--bg-elevated)",
    borderColor: isLive ? "var(--live-border)" : "var(--border-default)",
  };

  if (onRemove) {
    return (
      <span className={sharedClass} style={sharedStyle}>
        {inner}
        <button
          type="button"
          onClick={onRemove}
          className="ml-0.5 rounded-full p-0.5 opacity-60 hover:bg-[var(--bg-hover)] hover:opacity-100 cursor-pointer"
          aria-label={`Remove session ${info.title}`}
        >
          <X className="h-2.5 w-2.5" />
        </button>
      </span>
    );
  }

  if (info.url) {
    return (
      <a
        href={info.url}
        target="_blank"
        rel="noopener noreferrer"
        className={`${sharedClass} hover:bg-[var(--bg-hover)]`}
        style={sharedStyle}
      >
        {inner}
      </a>
    );
  }

  return (
    <span className={sharedClass} style={sharedStyle}>
      {inner}
    </span>
  );
}

interface SessionReferencePickerProps {
  selected: IssueSessionRef[];
  onChange: (next: IssueSessionRef[]) => void;
}

type GroupKey = "web_live" | "web_historical" | "cli_live" | "cli_historical" | "other";

const GROUP_META: Record<
  GroupKey,
  { label: string; channel: "web" | "cli" | "other"; lifecycle: "live" | "historical" | "other" }
> = {
  web_live: { label: "Web · Live", channel: "web", lifecycle: "live" },
  web_historical: { label: "Web · Historical", channel: "web", lifecycle: "historical" },
  cli_live: { label: "CLI · Live", channel: "cli", lifecycle: "live" },
  cli_historical: { label: "CLI · Historical", channel: "cli", lifecycle: "historical" },
  other: { label: "Other Sessions", channel: "other", lifecycle: "other" },
};

const GROUP_ORDER: GroupKey[] = [
  "web_live",
  "web_historical",
  "cli_live",
  "cli_historical",
  "other",
];

function groupKeyFor(entry: SessionCatalogEntry): GroupKey {
  const ch = (entry.channel || "").toLowerCase();
  const lc = (entry.lifecycle || "").toLowerCase();
  if (ch === "web" && lc === "live") return "web_live";
  if (ch === "web" && lc === "historical") return "web_historical";
  if (ch === "cli" && lc === "live") return "cli_live";
  if (ch === "cli" && lc === "historical") return "cli_historical";
  return "other";
}

export function SessionReferencePicker({
  selected,
  onChange,
}: SessionReferencePickerProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [channelFilter, setChannelFilter] = useState<"" | "web" | "cli">("");
  const [lifecycleFilter, setLifecycleFilter] = useState<"" | "live" | "historical">("");
  const [sessions, setSessions] = useState<SessionCatalogEntry[]>([]);
  const [source, setSource] = useState<string>("maestro");
  const [warning, setWarning] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [manualRef, setManualRef] = useState("");

  const containerRef = useRef<HTMLDivElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  const selectedKeys = useMemo(
    () => new Set(selected.map((ref) => sessionRefKey(ref))),
    [selected]
  );

  const fetchCatalog = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getSessionsCatalog({
        q: query.trim() || undefined,
        channel: channelFilter || undefined,
        lifecycle: lifecycleFilter || undefined,
        limit: 80,
      });
      setSessions(res.sessions || []);
      setSource(res.source || "maestro");
      setWarning(res.warning || null);
    } catch (err) {
      setSessions([]);
      setSource("unavailable");
      setWarning(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [query, channelFilter, lifecycleFilter]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => {
      void fetchCatalog();
    }, 120);
    return () => window.clearTimeout(timer);
  }, [open, fetchCatalog]);

  useEffect(() => {
    if (open) {
      window.setTimeout(() => searchInputRef.current?.focus(), 40);
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const handleOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", handleOutside);
    document.addEventListener("keydown", handleEsc);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      document.removeEventListener("keydown", handleEsc);
    };
  }, [open]);

  const toggleEntry = (entry: SessionCatalogEntry) => {
    const obj: Record<string, string> = {
      ref_id: entry.ref_id,
      title: entry.title,
      channel: entry.channel,
      provider: entry.provider,
      lifecycle: entry.lifecycle,
    };
    if (entry.url) obj.url = entry.url;
    if (entry.session_id) obj.session_id = entry.session_id;
    if (entry.device) obj.device = entry.device;
    if (entry.account) obj.account = entry.account;

    const key = sessionRefKey(obj);
    if (selectedKeys.has(key)) {
      onChange(selected.filter((r) => sessionRefKey(r) !== key));
    } else {
      onChange([...selected, obj]);
    }
  };

  const addManualRef = () => {
    const clean = manualRef.trim();
    if (!clean) return;
    const key = sessionRefKey(clean);
    if (!selectedKeys.has(key)) {
      onChange([...selected, clean]);
    }
    setManualRef("");
  };

  const grouped = useMemo(() => {
    const map: Record<GroupKey, SessionCatalogEntry[]> = {
      web_live: [],
      web_historical: [],
      cli_live: [],
      cli_historical: [],
      other: [],
    };
    for (const s of sessions) {
      map[groupKeyFor(s)].push(s);
    }
    return map;
  }, [sessions]);

  const hasAnySessions = sessions.length > 0;

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11.5px] font-medium transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
        style={{
          backgroundColor: open ? "var(--bg-hover)" : "var(--bg-surface)",
          borderColor: selected.length > 0 ? "var(--secondary-border)" : "var(--border-default)",
          color: selected.length > 0 ? "var(--secondary)" : "var(--ink-secondary)",
        }}
        title="Reference Web or CLI sessions"
      >
        <AtSign className="h-3.5 w-3.5" />
        <span>Reference Sessions</span>
        {selected.length > 0 && (
          <span
            className="rounded-full px-1.5 py-0.5 font-mono-tabular text-[10px] font-semibold"
            style={{
              backgroundColor: "var(--secondary-soft)",
              color: "var(--secondary)",
            }}
          >
            {selected.length}
          </span>
        )}
      </button>

      {open && (
        <div
          className="animate-modal-in absolute bottom-full left-0 z-50 mb-2 flex max-h-[420px] w-[min(480px,calc(100vw-2rem))] flex-col overflow-hidden rounded-xl border"
          style={{
            backgroundColor: "var(--bg-elevated)",
            borderColor: "var(--border-strong)",
            boxShadow: "var(--shadow-modal)",
          }}
        >
          {/* Header & Search */}
          <div
            className="space-y-2 border-b p-3"
            style={{ borderColor: "var(--border-subtle)" }}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <AtSign className="h-3.5 w-3.5" style={{ color: "var(--secondary)" }} />
                <span className="text-xs font-semibold">Reference Sessions</span>
                <span
                  className="font-mono-tabular text-[10px]"
                  style={{ color: "var(--ink-muted)" }}
                >
                  {source === "maestro" ? `${sessions.length} shown` : "offline"}
                </span>
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => void fetchCatalog()}
                  className="rounded-md p-1 hover:bg-[var(--bg-hover)] cursor-pointer"
                  style={{ color: "var(--ink-secondary)" }}
                  title="Refresh sessions"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
                </button>
                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  className="rounded-md p-1 hover:bg-[var(--bg-hover)] cursor-pointer"
                  style={{ color: "var(--ink-secondary)" }}
                  aria-label="Close session picker"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>

            <div className="relative">
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2"
                style={{ color: "var(--ink-muted)" }}
              />
              <input
                ref={searchInputRef}
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search by title, provider, project, or ID…"
                className="w-full rounded-lg border py-1.5 pl-8 pr-3 text-xs outline-none transition-colors focus:border-[var(--primary)]"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-default)",
                  color: "var(--ink-primary)",
                }}
              />
            </div>

            {/* Dual Segmented Filters: Channel & Lifecycle */}
            <div className="flex flex-wrap items-center gap-2">
              <div
                className="inline-flex rounded-lg border p-0.5 text-[11px]"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-subtle)",
                }}
                role="group"
                aria-label="Filter by channel"
              >
                {(
                  [
                    { value: "", label: "All" },
                    { value: "web", label: "Web" },
                    { value: "cli", label: "CLI" },
                  ] as const
                ).map((opt) => {
                  const active = channelFilter === opt.value;
                  return (
                    <button
                      key={opt.label}
                      type="button"
                      onClick={() => setChannelFilter(opt.value)}
                      className="inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium transition-colors cursor-pointer"
                      style={{
                        backgroundColor: active ? "var(--bg-hover)" : "transparent",
                        color: active ? "var(--ink-primary)" : "var(--ink-muted)",
                      }}
                    >
                      {opt.value === "web" && <Globe className="h-3 w-3" />}
                      {opt.value === "cli" && <Terminal className="h-3 w-3" />}
                      <span>{opt.label}</span>
                    </button>
                  );
                })}
              </div>

              <div
                className="inline-flex rounded-lg border p-0.5 text-[11px]"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-subtle)",
                }}
                role="group"
                aria-label="Filter by lifecycle"
              >
                {(
                  [
                    { value: "", label: "All" },
                    { value: "live", label: "Live" },
                    { value: "historical", label: "Historical" },
                  ] as const
                ).map((opt) => {
                  const active = lifecycleFilter === opt.value;
                  return (
                    <button
                      key={opt.label}
                      type="button"
                      onClick={() => setLifecycleFilter(opt.value)}
                      className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 font-medium transition-colors cursor-pointer"
                      style={{
                        backgroundColor: active ? "var(--bg-hover)" : "transparent",
                        color: active ? "var(--ink-primary)" : "var(--ink-muted)",
                      }}
                    >
                      {opt.value === "live" && (
                        <span
                          className="h-1.5 w-1.5 rounded-full animate-live-dot"
                          style={{ backgroundColor: "var(--live)" }}
                        />
                      )}
                      {opt.value === "historical" && <Archive className="h-3 w-3" />}
                      <span>{opt.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {/* Unavailable Banner */}
          {source === "unavailable" && (
            <div
              className="flex items-start gap-2 border-b px-3 py-2 text-[11px]"
              style={{
                backgroundColor: "var(--warn-soft)",
                borderColor: "var(--warn-border)",
                color: "var(--warn)",
              }}
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <div className="min-w-0 flex-1">
                <div className="font-medium">Maestro session catalog unavailable</div>
                <p className="mt-0.5 opacity-90">
                  {warning || "You can still add a session reference manually below."}
                </p>
              </div>
            </div>
          )}

          {/* Grouped Results */}
          <div className="min-h-0 flex-1 overflow-y-auto p-2">
            {loading && !hasAnySessions ? (
              <div
                className="flex items-center justify-center gap-2 py-8 text-xs"
                style={{ color: "var(--ink-muted)" }}
              >
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <span>Loading sessions…</span>
              </div>
            ) : !hasAnySessions ? (
              <div
                className="py-8 text-center text-xs"
                style={{ color: "var(--ink-muted)" }}
              >
                {source === "unavailable"
                  ? "Use manual reference input below."
                  : "No sessions match the current filters."}
              </div>
            ) : (
              <div className="space-y-3">
                {GROUP_ORDER.map((gk) => {
                  const items = grouped[gk];
                  if (items.length === 0) return null;
                  const meta = GROUP_META[gk];
                  return (
                    <div key={gk}>
                      <div
                        className="mb-1 flex items-center gap-1.5 px-2 font-mono-tabular text-[10px] font-semibold uppercase tracking-wider"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        {meta.channel === "web" && <Globe className="h-3 w-3" />}
                        {meta.channel === "cli" && <Terminal className="h-3 w-3" />}
                        {meta.lifecycle === "live" && (
                          <span
                            className="h-1.5 w-1.5 rounded-full animate-live-dot"
                            style={{ backgroundColor: "var(--live)" }}
                          />
                        )}
                        {meta.lifecycle === "historical" && (
                          <Archive className="h-2.5 w-2.5" />
                        )}
                        <span>{meta.label}</span>
                        <span className="ml-auto opacity-70">{items.length}</span>
                      </div>
                      <div className="space-y-0.5">
                        {items.map((entry) => {
                          const pStyle = providerStyle(entry.provider);
                          const candidateObj: Record<string, string> = {
                            ref_id: entry.ref_id,
                            title: entry.title,
                            channel: entry.channel,
                            provider: entry.provider,
                            lifecycle: entry.lifecycle,
                          };
                          const isSelected = selectedKeys.has(sessionRefKey(candidateObj));
                          const safeHref = entry.url ? sanitizeUrl(entry.url) : null;
                          const subtitleParts = [
                            entry.device,
                            entry.account,
                            entry.project,
                          ].filter(Boolean);
                          const rel = formatRelativeTime(entry.updated_at || entry.created_at);

                          return (
                            <div
                              key={`${gk}-${entry.ref_id}`}
                              role="checkbox"
                              aria-checked={isSelected}
                              tabIndex={0}
                              onClick={() => toggleEntry(entry)}
                              onKeyDown={(e) => {
                                if (e.key === "Enter" || e.key === " ") {
                                  e.preventDefault();
                                  toggleEntry(entry);
                                }
                              }}
                              className="group flex items-start gap-2.5 rounded-lg px-2 py-2 text-left transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
                              style={{
                                backgroundColor: isSelected
                                  ? "var(--secondary-soft)"
                                  : "transparent",
                                boxShadow: isSelected
                                  ? "inset 0 0 0 1px var(--secondary-border)"
                                  : "none",
                              }}
                            >
                              {/* Checkbox */}
                              <span
                                className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors"
                                style={{
                                  backgroundColor: isSelected
                                    ? "var(--secondary)"
                                    : "var(--bg-input)",
                                  borderColor: isSelected
                                    ? "var(--secondary)"
                                    : "var(--border-strong)",
                                  color: "#0b0c0e",
                                }}
                              >
                                {isSelected && <Check className="h-3 w-3 stroke-[3]" />}
                              </span>

                              {/* Content */}
                              <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-1.5">
                                  <span
                                    className="shrink-0 rounded px-1.5 py-0.5 font-mono-tabular text-[9.5px] font-semibold uppercase"
                                    style={{
                                      backgroundColor: pStyle.bg,
                                      color: pStyle.color,
                                    }}
                                  >
                                    {pStyle.label}
                                  </span>
                                  <span
                                    className="truncate text-xs font-medium"
                                    style={{ color: "var(--ink-primary)" }}
                                  >
                                    {entry.title}
                                  </span>
                                </div>
                                <div
                                  className="mt-0.5 flex items-center gap-2 text-[10.5px]"
                                  style={{ color: "var(--ink-muted)" }}
                                >
                                  <span className="truncate">
                                    {subtitleParts.length > 0
                                      ? subtitleParts.join(" · ")
                                      : entry.ref_id}
                                  </span>
                                  {rel && (
                                    <span className="ml-auto shrink-0 font-mono-tabular">
                                      {rel}
                                    </span>
                                  )}
                                </div>
                              </div>

                              {safeHref && (
                                <a
                                  href={safeHref}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  onClick={(e) => e.stopPropagation()}
                                  className="mt-0.5 rounded p-1 opacity-50 hover:bg-[var(--bg-elevated)] hover:opacity-100"
                                  style={{ color: "var(--ink-secondary)" }}
                                  title="Open session"
                                >
                                  <ExternalLink className="h-3 w-3" />
                                </a>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Manual Reference Fallback */}
          <div
            className="flex items-center gap-1.5 border-t p-2.5"
            style={{
              backgroundColor: "var(--bg-surface)",
              borderColor: "var(--border-subtle)",
            }}
          >
            <input
              type="text"
              value={manualRef}
              onChange={(e) => setManualRef(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  addManualRef();
                }
              }}
              placeholder="Or add manual session ref / ID…"
              className="min-w-0 flex-1 rounded-lg border px-2.5 py-1.5 font-mono-tabular text-[11px] outline-none focus:border-[var(--primary)]"
              style={{
                backgroundColor: "var(--bg-input)",
                borderColor: "var(--border-default)",
                color: "var(--ink-primary)",
              }}
            />
            <button
              type="button"
              onClick={addManualRef}
              disabled={!manualRef.trim()}
              className="inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[11px] font-medium transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-40 cursor-pointer"
              style={{
                backgroundColor: "var(--bg-elevated)",
                borderColor: "var(--border-default)",
                color: "var(--ink-primary)",
              }}
            >
              <Plus className="h-3 w-3" />
              <span>Add</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
