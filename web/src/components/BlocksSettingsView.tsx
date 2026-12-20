import { useEffect, useState } from "react";
import {
  Clock,
  Coffee,
  FileCode2,
  Moon,
  RefreshCw,
  RotateCcw,
  Users,
} from "lucide-react";
import { api } from "../api/client";
import type { BlocksResponse, ConfigResponse } from "../types";
import { formatTimeHM, parseHMToMinutes } from "../lib/format";

interface BlocksSettingsViewProps {
  blocksData: BlocksResponse | null;
  onToggleBlock: (key: string, currentlyPaused: boolean) => void;
  onResumeAll: () => void;
  onToast: (kind: "success" | "error" | "info", title: string, detail?: string) => void;
  onConfigReloaded: () => void;
}

function DayRhythmStrip({ blocksData }: { blocksData: BlocksResponse }) {
  const totalDay = 24 * 60;

  const renderSpans = (startHM: string, endHM: string) => {
    const s = parseHMToMinutes(startHM);
    const e = parseHMToMinutes(endHM);
    if (e > s) return [{ left: (s / totalDay) * 100, width: ((e - s) / totalDay) * 100 }];
    // Overnight wrap
    return [
      { left: (s / totalDay) * 100, width: ((totalDay - s) / totalDay) * 100 },
      { left: 0, width: (e / totalDay) * 100 },
    ];
  };

  return (
    <div
      className="rounded-2xl border p-5"
      style={{
        backgroundColor: "var(--bg-surface)",
        borderColor: "var(--border-subtle)",
        boxShadow: "var(--shadow-card)",
      }}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <span
            className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest"
            style={{ color: "var(--ink-muted)" }}
          >
            24-Hour Day Rhythm
          </span>
          <p className="mt-0.5 text-xs" style={{ color: "var(--ink-secondary)" }}>
            Work windows, sleep, breaks, and recurring meetings mapped across the clock ({blocksData.timezone}).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3 text-[11px]" style={{ color: "var(--ink-secondary)" }}>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: "var(--primary-soft)", border: "1px solid var(--primary-border)" }} />
            Work Window
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: "var(--block-break)", border: "1px solid var(--block-break-border)" }} />
            Break
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: "var(--block-meeting)", border: "1px solid var(--block-meeting-border)" }} />
            Meeting
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: "var(--block-sleep)", border: "1px solid var(--block-sleep-border)" }} />
            Sleep
          </span>
        </div>
      </div>

      {/* 24h Band */}
      <div className="mt-5">
        <div
          className="relative h-14 w-full overflow-hidden rounded-xl border"
          style={{ backgroundColor: "var(--bg-input)", borderColor: "var(--border-default)" }}
        >
          {/* Hour grid lines */}
          {[3, 6, 9, 12, 15, 18, 21].map((h) => (
            <div
              key={h}
              className="absolute bottom-0 top-0 border-l"
              style={{ left: `${(h / 24) * 100}%`, borderColor: "var(--border-subtle)" }}
            />
          ))}

          {/* Work windows */}
          {blocksData.work_windows.map((w, idx) =>
            renderSpans(w.start_time, w.end_time).map((span, j) => (
              <div
                key={`ww-${idx}-${j}`}
                title={`Work window: ${w.start_time}–${w.end_time}`}
                className="absolute bottom-1 top-1 rounded-md border"
                style={{
                  left: `${span.left}%`,
                  width: `${span.width}%`,
                  backgroundColor: "var(--primary-soft)",
                  borderColor: "var(--primary-border)",
                }}
              />
            ))
          )}

          {/* Recurring blocks */}
          {blocksData.blocks.map((b, idx) => {
            const bg =
              b.kind === "sleep"
                ? "var(--block-sleep)"
                : b.kind === "meeting"
                ? "var(--block-meeting)"
                : "var(--block-break)";
            const border =
              b.kind === "sleep"
                ? "var(--block-sleep-border)"
                : b.kind === "meeting"
                ? "var(--block-meeting-border)"
                : "var(--block-break-border)";
            return renderSpans(b.start_time, b.end_time).map((span, j) => (
              <div
                key={`blk-${idx}-${j}`}
                title={`${b.name}: ${b.start_time}–${b.end_time}${b.paused ? " (paused)" : ""}`}
                className={`absolute bottom-2 top-2 rounded border ${
                  b.paused ? "border-dashed opacity-35" : "bg-hatch"
                }`}
                style={{
                  left: `${span.left}%`,
                  width: `${Math.max(span.width, 0.8)}%`,
                  backgroundColor: bg,
                  borderColor: border,
                }}
              />
            ));
          })}
        </div>

        {/* Hour tick labels */}
        <div className="mt-1.5 flex justify-between font-mono-tabular text-[10px]" style={{ color: "var(--ink-muted)" }}>
          <span>00:00</span>
          <span>06:00</span>
          <span>12:00</span>
          <span>18:00</span>
          <span>24:00</span>
        </div>
      </div>
    </div>
  );
}

export function BlocksSettingsView({
  blocksData,
  onToggleBlock,
  onResumeAll,
  onToast,
  onConfigReloaded,
}: BlocksSettingsViewProps) {
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [reloading, setReloading] = useState(false);

  useEffect(() => {
    api
      .getConfig()
      .then(setConfig)
      .catch(() => {});
  }, []);

  const handleReload = async () => {
    setReloading(true);
    try {
      await api.reloadConfig();
      const fresh = await api.getConfig();
      setConfig(fresh);
      onConfigReloaded();
      onToast("success", "Configuration reloaded from disk");
    } catch (err) {
      onToast("error", "Reload failed", err instanceof Error ? err.message : String(err));
    } finally {
      setReloading(false);
    }
  };

  const pausedCount = blocksData?.blocks.filter((b) => b.paused).length || 0;

  return (
    <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-6 px-4 py-5 sm:px-7 sm:py-6 lg:h-full lg:overflow-hidden">
      <header className="flex shrink-0 flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-serif-display text-3xl leading-none tracking-tight sm:text-[38px]">
            Rhythm &amp; Config
          </h1>
          <p className="mt-1.5 text-xs" style={{ color: "var(--ink-secondary)" }}>
            Work windows, recurring time blocks, and session overrides
          </p>
        </div>

        <div className="flex items-center gap-2">
          {pausedCount > 0 && (
            <button
              onClick={onResumeAll}
              className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] cursor-pointer"
              style={{ borderColor: "var(--live-border)", color: "var(--live)" }}
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Resume All ({pausedCount})
            </button>
          )}
          <button
            onClick={handleReload}
            disabled={reloading}
            className="flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-[var(--bg-hover)] disabled:opacity-50 cursor-pointer"
            style={{
              backgroundColor: "var(--bg-surface)",
              borderColor: "var(--border-default)",
            }}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${reloading ? "animate-spin" : ""}`} />
            Reload config.toml
          </button>
        </div>
      </header>

      {blocksData && (
        <div className="shrink-0">
          <DayRhythmStrip blocksData={blocksData} />
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 lg:min-h-0 lg:flex-1 lg:grid-cols-2 lg:overflow-hidden">
        {/* Recurring Blocks Control */}
        <section
          className="flex flex-col rounded-2xl border p-5 lg:h-full lg:min-h-0 lg:overflow-hidden"
          style={{
            backgroundColor: "var(--bg-surface)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex shrink-0 items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold">Recurring Time Blocks</h2>
              <p className="mt-0.5 text-xs" style={{ color: "var(--ink-muted)" }}>
                Pausing affects only the live server session; config.toml is never modified.
              </p>
            </div>
          </div>

          <div className="mt-4 space-y-2 lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:pr-0.5">
            {!blocksData || blocksData.blocks.length === 0 ? (
              <p className="py-6 text-center text-xs" style={{ color: "var(--ink-muted)" }}>
                No recurring blocks configured.
              </p>
            ) : (
              blocksData.blocks.map((b) => {
                const Icon =
                  b.kind === "break" ? Coffee : b.kind === "sleep" ? Moon : b.kind === "meeting" ? Users : Clock;
                return (
                  <div
                    key={`${b.key}-${b.start_time}`}
                    className="flex items-center justify-between gap-3 rounded-xl border px-3.5 py-3"
                    style={{
                      backgroundColor: b.paused ? "transparent" : "var(--bg-elevated)",
                      borderColor: "var(--border-subtle)",
                    }}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <Icon className="h-4 w-4 shrink-0" style={{ color: "var(--ink-secondary)" }} />
                      <div className="min-w-0">
                        <div className={`text-xs font-semibold ${b.paused ? "line-through opacity-60" : ""}`}>
                          {b.name}
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 font-mono-tabular text-[11px]" style={{ color: "var(--ink-muted)" }}>
                          <span>
                            {b.start_time} – {b.end_time}
                          </span>
                          <span>· {b.kind}</span>
                          <span>
                            · {b.days.length === 7 ? "Every day" : b.days.map((d) => d.slice(0, 3)).join(", ")}
                          </span>
                        </div>
                      </div>
                    </div>

                    <button
                      onClick={() => onToggleBlock(b.key, b.paused)}
                      className="rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
                      style={{
                        borderColor: b.paused ? "var(--live-border)" : "var(--border-default)",
                        color: b.paused ? "var(--live)" : "var(--ink-secondary)",
                      }}
                    >
                      {b.paused ? "Resume" : "Pause"}
                    </button>
                  </div>
                );
              })
            )}
          </div>

          {blocksData && blocksData.ad_hoc_meetings.length > 0 && (
            <div className="mt-5 border-t pt-4" style={{ borderColor: "var(--border-subtle)" }}>
              <h3 className="font-mono-tabular text-[10px] font-semibold uppercase tracking-widest" style={{ color: "var(--ink-muted)" }}>
                Synced Ad-Hoc Meetings
              </h3>
              <div className="mt-2 space-y-1.5">
                {blocksData.ad_hoc_meetings.map((m, idx) => (
                  <div
                    key={idx}
                    className="flex items-center justify-between rounded-lg border px-3 py-2 text-xs"
                    style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}
                  >
                    <span className="font-medium">{m.label}</span>
                    <span className="font-mono-tabular text-[11px]" style={{ color: "var(--ink-secondary)" }}>
                      {formatTimeHM(m.start, blocksData.timezone)} – {formatTimeHM(m.end, blocksData.timezone)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* Configuration Inspector */}
        <section
          className="flex flex-col rounded-2xl border p-5 lg:h-full lg:min-h-0 lg:overflow-hidden"
          style={{
            backgroundColor: "var(--bg-surface)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex shrink-0 items-center gap-2">
            <FileCode2 className="h-4 w-4" style={{ color: "var(--primary)" }} />
            <h2 className="text-sm font-semibold">Configuration</h2>
          </div>

          {config && (
            <>
              <div className="mt-3 grid shrink-0 grid-cols-2 gap-2.5 text-xs">
                <div className="rounded-lg border p-2.5" style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>Timezone</div>
                  <div className="mt-0.5 font-mono-tabular font-semibold">{config.timezone}</div>
                </div>
                <div className="rounded-lg border p-2.5" style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>Default Estimate</div>
                  <div className="mt-0.5 font-mono-tabular font-semibold">{config.default_task_duration_minutes}m</div>
                </div>
                <div className="col-span-2 rounded-lg border p-2.5" style={{ backgroundColor: "var(--bg-elevated)", borderColor: "var(--border-subtle)" }}>
                  <div className="text-[10px]" style={{ color: "var(--ink-muted)" }}>Config Path</div>
                  <div className="mt-0.5 truncate font-mono-tabular text-[11px]" style={{ color: "var(--ink-secondary)" }}>
                    {config.path}
                  </div>
                </div>
              </div>

              {config.raw_toml && (
                <pre
                  className="font-mono-tabular mt-4 max-h-72 flex-1 overflow-auto rounded-xl border p-3.5 text-[11px] leading-relaxed lg:min-h-0 lg:max-h-none"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-subtle)",
                    color: "var(--ink-secondary)",
                  }}
                >
                  {config.raw_toml}
                </pre>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}
