import { Loader2 } from "lucide-react";
import { useSyncExternalStore } from "react";
import { serverStatus } from "../../../lib/serverStatus";

/** Shown while reads are being retried because the free-tier backend is waking up. */
export default function ServerWakingBanner() {
  const waking = useSyncExternalStore(serverStatus.subscribe, serverStatus.getSnapshot);
  if (!waking) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      className="flex items-center gap-3 px-6 py-3 text-sm bg-elevated border-b border-border text-ink-secondary"
    >
      <Loader2 className="w-4 h-4 shrink-0 animate-spin text-primary-500" aria-hidden="true" />
      <span>
        Waking up the server. This demo runs on free hosting that sleeps when idle, so the
        first load can take up to a minute. It will continue automatically.
      </span>
    </div>
  );
}
