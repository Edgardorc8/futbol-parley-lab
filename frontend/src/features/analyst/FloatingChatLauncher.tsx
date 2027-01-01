import { IconMessageCircle } from "@tabler/icons-react";
import { lazy, Suspense, useState } from "react";
import type { ChatQuotaInfo } from "../../types/centro";

// Carga bajo demanda para mantener el bundle inicial dentro del presupuesto (AGENTS.md §8)
const FloatingChatDrawer = lazy(() => import("./FloatingChatDrawer"));

export function FloatingChatLauncher() {
  const [open, setOpen] = useState(false);
  const [quota, setQuota] = useState<ChatQuotaInfo | null>(null);

  const quotaLabel = !quota
    ? ""
    : quota.ilimitado
      ? "∞"
      : `${quota.restantes ?? 0}/${(quota.limite_plan ?? 0) + (quota.extra_creditos ?? 0)}`;

  if (!open) {
    return (
      <button
        type="button"
        className="fchat-fab"
        aria-label="Abrir Chat Analista"
        onClick={() => setOpen(true)}
      >
        <IconMessageCircle size={20} stroke={2} aria-hidden="true" />
        <span>Chat Analista</span>
        {quotaLabel ? <span className="fchat-fab-quota">{quotaLabel}</span> : null}
      </button>
    );
  }

  return (
    <Suspense
      fallback={
        <div className="fchat-panel" role="status" aria-live="polite">
          <div className="empty-state">
            <p>Cargando Chat Analista...</p>
          </div>
        </div>
      }
    >
      <FloatingChatDrawer onClose={() => setOpen(false)} onQuotaUpdate={setQuota} />
    </Suspense>
  );
}
