import { useEffect, useState } from "react";
import { ExternalLink, KeyRound, RefreshCw, X } from "lucide-react";
import { api } from "../api/client";

interface GoogleAuthModalProps {
  open: boolean;
  reason?: string | null;
  onClose: () => void;
  onAuthenticated: () => void;
}

export function GoogleAuthModal({
  open,
  reason,
  onClose,
  onAuthenticated,
}: GoogleAuthModalProps) {
  const [loadingUrl, setLoadingUrl] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [authUrl, setAuthUrl] = useState<string | null>(null);
  const [stateToken, setStateToken] = useState<string | null>(null);
  const [callbackUrl, setCallbackUrl] = useState("");
  const [error, setError] = useState<string | null>(null);

  const startSession = async () => {
    setLoadingUrl(true);
    setError(null);
    setCallbackUrl("");
    try {
      const res = await api.startGoogleAuth();
      setAuthUrl(res.auth_url);
      setStateToken(res.state);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingUrl(false);
    }
  };

  useEffect(() => {
    if (open) {
      startSession();
    } else {
      setAuthUrl(null);
      setStateToken(null);
      setCallbackUrl("");
      setError(null);
    }
  }, [open]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!stateToken || !callbackUrl.trim()) return;
    setSubmitting(true);
    setError(null);
    try {
      await api.completeGoogleAuth(stateToken, callbackUrl.trim());
      onAuthenticated();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: "rgba(0, 0, 0, 0.68)", backdropFilter: "blur(6px)" }}
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-2xl border p-6 shadow-2xl"
        style={{
          background: "var(--surface-1)",
          borderColor: "var(--border-subtle)",
          color: "var(--text-primary)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div
              className="flex h-9 w-9 items-center justify-center rounded-xl"
              style={{ background: "var(--accent-soft)", color: "var(--accent)" }}
            >
              <KeyRound className="h-4 w-4" />
            </div>
            <div>
              <h2 className="text-base font-semibold tracking-tight">
                Re-authenticate Google Account
              </h2>
              <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                Authorize Google Docs &amp; Calendar directly from Chronix
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 transition hover:opacity-80"
            style={{ color: "var(--text-muted)" }}
            aria-label="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {reason && (
          <div
            className="mt-4 rounded-xl border px-3 py-2 text-xs"
            style={{
              background: "var(--surface-2)",
              borderColor: "var(--border-subtle)",
              color: "var(--text-secondary)",
            }}
          >
            {reason}
          </div>
        )}

        <div className="mt-4 space-y-4">
          <div className="space-y-2">
            <p className="text-xs font-medium uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
              Step 1 — Approve access in Google
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <a
                href={authUrl || "#"}
                target="_blank"
                rel="noopener noreferrer"
                className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-medium transition ${
                  !authUrl ? "pointer-events-none opacity-50" : "hover:opacity-90"
                }`}
                style={{ background: "var(--accent)", color: "#0b0c0e" }}
              >
                <ExternalLink className="h-4 w-4" />
                {loadingUrl ? "Preparing sign-in link…" : "Open Google Sign-In"}
              </a>
              <button
                type="button"
                onClick={startSession}
                disabled={loadingUrl}
                className="inline-flex items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-medium transition hover:opacity-85 disabled:opacity-50"
                style={{
                  borderColor: "var(--border-subtle)",
                  background: "var(--surface-2)",
                  color: "var(--text-secondary)",
                }}
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loadingUrl ? "animate-spin" : ""}`} />
                New link
              </button>
            </div>
          </div>

          <form onSubmit={handleSubmit} className="space-y-2.5">
            <label
              htmlFor="google-oauth-callback"
              className="block text-xs font-medium uppercase tracking-wider"
              style={{ color: "var(--text-muted)" }}
            >
              Step 2 — Paste the final redirect URL
            </label>
            <p className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
              After approving access, your browser will redirect to a{" "}
              <code className="rounded px-1 py-0.5 text-[11px]" style={{ background: "var(--surface-2)" }}>
                http://localhost:…
              </code>{" "}
              page (which may say the site can&apos;t be reached — that&apos;s expected). Copy the
              entire URL from the browser&apos;s address bar and paste it here:
            </p>
            <input
              id="google-oauth-callback"
              type="url"
              required
              value={callbackUrl}
              onChange={(e) => setCallbackUrl(e.target.value)}
              placeholder="http://localhost:12345/?state=...&code=..."
              className="w-full rounded-xl border px-3 py-2 font-mono text-xs outline-none transition"
              style={{
                background: "var(--surface-2)",
                borderColor: "var(--border-subtle)",
                color: "var(--text-primary)",
              }}
            />

            {error && (
              <p className="text-xs" style={{ color: "#f87171" }}>
                {error}
              </p>
            )}

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={onClose}
                className="rounded-xl border px-3.5 py-2 text-xs font-medium transition hover:opacity-85"
                style={{
                  borderColor: "var(--border-subtle)",
                  color: "var(--text-secondary)",
                }}
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting || !stateToken || !callbackUrl.trim()}
                className="rounded-xl px-4 py-2 text-xs font-semibold transition hover:opacity-90 disabled:opacity-50"
                style={{ background: "var(--accent)", color: "#0b0c0e" }}
              >
                {submitting ? "Completing sign-in…" : "Complete Sign-In & Sync"}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
}
