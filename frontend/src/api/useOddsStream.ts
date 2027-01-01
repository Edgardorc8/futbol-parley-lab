/* Hook SSE /api/v1/stream/odds?game_id=... con backoff exponencial 1s..30s máx 5 intentos (§17) */
import { useCallback, useEffect, useRef, useState } from "react";
import { getAccessToken } from "../auth/tokenStore";
import type { OddsSnapshot } from "../types/api";

export type StreamConnectionState = "idle" | "connecting" | "open" | "reconnecting" | "failed";

const BACKOFF_MS = [1000, 2000, 4000, 8000, 30000] as const;

interface OddsStreamEvent {
  game_id: string;
  count: number;
  updated_at: string;
  snapshots: OddsSnapshot[];
}

export function useOddsStream(gameId: string | null) {
  const [snapshots, setSnapshots] = useState<OddsSnapshot[]>([]);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [state, setState] = useState<StreamConnectionState>("idle");
  const [retryCount, setRetryCount] = useState(0);
  const [reconnectSeed, setReconnectSeed] = useState(0);
  const timerRef = useRef<number | null>(null);

  const reconnect = useCallback(() => {
    setRetryCount(0);
    setReconnectSeed((prev) => prev + 1);
  }, []);

  useEffect(() => {
    if (!gameId) {
      setSnapshots([]);
      setState("idle");
      return;
    }

    let cancelled = false;
    let controller: AbortController | null = null;

    const connect = async (attempt: number) => {
      if (cancelled) return;
      setState(attempt === 0 ? "connecting" : "reconnecting");
      controller = new AbortController();

      try {
        const token = getAccessToken();
        const headers: Record<string, string> = { Accept: "text/event-stream" };
        if (token) {
          headers.Authorization = `Bearer ${token}`;
        }

        const resp = await fetch(`/api/v1/stream/odds?game_id=${encodeURIComponent(gameId)}`, {
          method: "GET",
          credentials: "include",
          headers,
          signal: controller.signal,
        });

        if (!resp.ok || !resp.body) {
          throw new Error(`HTTP ${resp.status}`);
        }

        setState("open");
        setRetryCount(0);

        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (!cancelled) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split("\n\n");
          buffer = frames.pop() ?? "";
          for (const frame of frames) {
            const dataLine = frame
              .split("\n")
              .find((line) => line.startsWith("data: "));
            if (!dataLine) continue;
            try {
              const parsed = JSON.parse(dataLine.slice(6)) as Partial<OddsStreamEvent>;
              if (Array.isArray(parsed.snapshots)) {
                setSnapshots(parsed.snapshots);
              }
              if (typeof parsed.updated_at === "string") {
                setUpdatedAt(parsed.updated_at);
              }
            } catch {
              // Ignorar frames malformados
            }
          }
        }
      } catch (err) {
        if (cancelled || (err instanceof DOMException && err.name === "AbortError")) {
          return;
        }
        const nextAttempt = attempt + 1;
        setRetryCount(nextAttempt);
        if (nextAttempt > BACKOFF_MS.length) {
          setState("failed");
          return;
        }
        const delay = BACKOFF_MS[nextAttempt - 1] ?? 30000;
        setState("reconnecting");
        timerRef.current = window.setTimeout(() => {
          void connect(nextAttempt);
        }, delay);
      }
    };

    void connect(0);

    return () => {
      cancelled = true;
      controller?.abort();
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [gameId, reconnectSeed]);

  return {
    snapshots,
    updatedAt,
    state,
    retryCount,
    retriesExhausted: state === "failed",
    reconnect,
  };
}
