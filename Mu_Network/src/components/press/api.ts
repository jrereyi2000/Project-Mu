// The Press Room's read-only client (PRESSER_HISTORY_PLAN §2.2/§2.3/§2.4, U3; PROJECT_SPEC §4.6c, §5.2):
// `#press` and `#press-<id>` read `server/press_api.py`'s `archive_router` (`/api/press`). Every call is a bare
// GET — the archive and the presser page never send a body, a content type or another method — and the shapes are
// the ones `types/press.ts` declares. A 404 is not an error here: it means the press API is not mounted (or the
// presser isn't on file), and the pages say so in their own words.
import { useCallback, useEffect, useState } from "react";
import { API_BASE } from "../../api";
import { toState } from "../franchise/RosterCapModule";

/** An answer from `/api/press` that wasn't 2xx; `status` lets a 404 read as "nothing on file". */
export class PressApiError extends Error {
  status: number;
  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
  }
}

/** GET `${API_BASE}/api/press{path}`; JSON in and out; a non-2xx answer throws PressApiError with the API's detail. */
export async function pressFetch<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}/api/press${path}`);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const j = await res.json();
      if (j && typeof j.detail === "string") detail = j.detail;
    } catch { /* not JSON */ }
    throw new PressApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

/** `toState`, with this client's 404 (the route isn't mounted, or the presser isn't on file) as "unavailable".

 * A 404 keeps the API's own `detail` (`Team 'ZZZ' not found` for a stale `#press?team=ZZZ`): the archive needs it
 * to name the team it could not find instead of telling the reader the whole backend is missing (audit F2). */
export type PressState<T> =
  | { status: "loading" }
  | { status: "unavailable"; detail?: string }
  | { status: "error"; message: string; code?: number }
  | { status: "ready"; data: T };

function pressState<T>(err: unknown): PressState<T> {
  if (err instanceof PressApiError) {
    if (err.status === 404) return { status: "unavailable", detail: err.message };
    return { status: "error", message: err.message, code: err.status };
  }
  return toState<T>(err) as PressState<T>;
}

/** GET a press path; `reload()` refetches without dropping the current data (the shape of `useFranchiseData`). */
export function usePressData<T>(path: string): [PressState<T>, () => void] {
  const [state, setState] = useState<PressState<T>>({ status: "loading" });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    pressFetch<T>(path)
      .then((data) => live && setState({ status: "ready", data }))
      .catch((e) => live && setState(pressState<T>(e)));
    return () => { live = false; };
  }, [path, tick]);
  useEffect(() => setState({ status: "loading" }), [path]);
  return [state, useCallback(() => setTick((t) => t + 1), [])];
}
