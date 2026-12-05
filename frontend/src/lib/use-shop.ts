"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { FeedEvent, ShopState } from "./contracts";
import { decodeEvent, decodeState, eventVersion, mergeBoard, mergeSnapshot } from "./state";
import fixture from "./mock-state.json";

export function useShop(mock: boolean) {
  const [state, setState] = useState<ShopState | null>(mock ? decodeState(fixture) : null);
  const [board, setBoard] = useState<ShopState | null>(mock ? decodeState(fixture) : null);
  const [connection, setConnection] = useState<"connected" | "reconnecting" | "mock">(mock ? "mock" : "reconnecting");
  const [error, setError] = useState<string | null>(null);
  const [events, setEvents] = useState<FeedEvent[]>([]);
  const [retryCount, setRetry] = useState(0);
  const retry = useCallback(() => setRetry(n => n + 1), []);
  const eventId = useRef(0);
  const refreshRef = useRef<() => void>(() => {});
  const refresh = useCallback(() => refreshRef.current(), []);
  const clearActivity = useCallback(() => setEvents([]), []);

  useEffect(() => {
    if (mock) return;
    let alive = true, socket: WebSocket | null = null, attempts = 0, minimumVersion = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let refreshTimer: ReturnType<typeof setTimeout> | undefined;
    let inFlight = false, again = false, epoch = 0;
    const controllers = new Set<AbortController>();
    const refresh = async () => {
      if (!alive) return;
      if (inFlight) { again = true; return; }
      inFlight = true;
      const startedEpoch = epoch;
      const requestedVersion = minimumVersion;
      const controller = new AbortController();
      controllers.add(controller);
      const timeout = setTimeout(() => controller.abort(), 8000);
      try {
        // Next rewrites this exact path to NEXT_PUBLIC_API_URL, avoiding browser CORS.
        const response = await fetch("/api/shop/state", { signal: controller.signal, cache: "no-store" });
        if (!response.ok) throw new Error(`Shop API returned HTTP ${response.status}.`);
        const incoming = decodeState(await response.json());
        if (!alive || startedEpoch !== epoch) { again = true; return; }
        if (incoming.state_version < minimumVersion) {
          // A newer WebSocket commit can overtake an already-running GET during reset.
          // Discard that ordinary race silently; only a genuine version rollback is an error.
          if (incoming.state_version < requestedVersion) {
            setError("An older snapshot was ignored. If the backend restarted, reload this page.");
          }
          return;
        }
        minimumVersion = Math.max(minimumVersion, incoming.state_version);
        setState(current => mergeSnapshot(current, incoming, minimumVersion));
        setBoard(current => mergeBoard(current, incoming, minimumVersion));
        setError(null);
        if (incoming.solving) refreshTimer = setTimeout(() => void refresh(), 500);
      } catch (cause) {
        if (alive) setError(cause instanceof Error ? cause.message : "Cannot reach the shop.");
      } finally {
        clearTimeout(timeout);
        controllers.delete(controller);
        inFlight = false;
        if (alive && again) { again = false; void refresh(); }
      }
    };
    refreshRef.current = () => { void refresh(); };
    const connect = () => {
      if (!alive) return;
      try {
        const base = process.env.NEXT_PUBLIC_WS_URL || "ws://127.0.0.1:8000";
        const url = new URL(base);
        url.pathname = url.pathname.replace(/\/$/, "").replace(/\/ws$/, "") + "/ws";
        socket = new WebSocket(url);
      } catch {
        setError("Invalid WebSocket address. Check NEXT_PUBLIC_WS_URL.");
        return;
      }
      socket.onopen = () => {
        if (!alive) return;
        attempts = 0; epoch += 1; setConnection("connected"); void refresh();
      };
      socket.onmessage = ({ data }) => {
        if (!alive) return;
        try {
          const event = decodeEvent(data);
          const version = eventVersion(event);
          if (version !== null && version < minimumVersion) return;
          if (version !== null) minimumVersion = Math.max(minimumVersion, version);
          setEvents(items => [{ ...event, id: ++eventId.current,
            received: new Date().toLocaleTimeString("en-GB") }, ...items].slice(0, 150));
          void refresh();
          // Graph metadata may settle just after the publication callback returns.
          if (refreshTimer) clearTimeout(refreshTimer);
          refreshTimer = setTimeout(() => void refresh(), 250);
        } catch { setError("An invalid live event was ignored; refreshing the shop."); void refresh(); }
      };
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        if (!alive) return;
        setConnection("reconnecting");
        timer = setTimeout(connect, Math.min(30000, 500 * 2 ** attempts++));
      };
    };
    void refresh(); connect();
    // Read-only reconciliation catches silent server restarts and settled thread statuses.
    const poll = setInterval(() => void refresh(), 5000);
    return () => {
      alive = false; clearInterval(poll); clearTimeout(timer); clearTimeout(refreshTimer);
      controllers.forEach(c => c.abort());
      if (socket) { socket.onclose = null; socket.close(); }
    };
  }, [mock, retryCount]);
  return { state, board, connection, error, events, retry, refresh, clearActivity };
}
