"use client";

import { useEffect, useState } from "react";

export interface Polled<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
}

/** Calls `load` now and every `everyMs`, and again when `key` changes. Keeps the last good data if a later call fails.
 *  Pass `key = null` to pause (for example when nothing is selected yet). */
export function usePolling<T>(load: () => Promise<T>, everyMs: number, key: string | null): Polled<T> {
  const [state, setState] = useState<Polled<T>>({ data: null, error: null, loading: key !== null });

  useEffect(() => {
    if (key === null) {
      setState({ data: null, error: null, loading: false });
      return;
    }
    let cancelled = false;
    setState((previous) => ({ ...previous, data: null, loading: true }));
    const run = async () => {
      try {
        const data = await load();
        if (!cancelled) setState({ data, error: null, loading: false });
      } catch (error) {
        if (!cancelled) setState((previous) => ({ ...previous, error: error instanceof Error ? error.message : "Request failed", loading: false }));
      }
    };
    void run();
    const timer = setInterval(run, everyMs);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
    // `load` is recreated on every render; `key` says when it really changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, everyMs]);

  return state;
}
