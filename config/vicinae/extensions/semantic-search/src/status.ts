import { useCallback, useEffect, useRef, useState } from "react";
import * as daemon from "./daemon";
import type { Status } from "./daemon";

/** The service's status, polled faster while an indexing pass runs. */
export function useStatus(): { state?: Status; error?: daemon.ServiceError; refresh: () => void } {
  const [state, setState] = useState<Status | undefined>();
  const [error, setError] = useState<daemon.ServiceError | undefined>();
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const alive = useRef(true);

  const poll = useCallback(async () => {
    clearTimeout(timer.current);
    let next = 8000;
    try {
      const fresh = await daemon.status();
      if (!alive.current) return;
      setState(fresh);
      setError(undefined);
      if (fresh.index.phase !== "idle") next = 1500;
    } catch (failure) {
      if (!alive.current) return;
      setError(failure instanceof daemon.ServiceError ? failure : new daemon.ServiceError(String(failure)));
    }
    timer.current = setTimeout(poll, next);
  }, []);

  useEffect(() => {
    alive.current = true;
    poll();
    return () => {
      alive.current = false;
      clearTimeout(timer.current);
    };
  }, [poll]);

  return { state, error, refresh: poll };
}
