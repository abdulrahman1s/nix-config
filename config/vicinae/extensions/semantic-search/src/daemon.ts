// Client for the local search service (semsearch), which listens on a unix
// socket in the user's runtime directory. Nothing here loads a model or reads
// user files: the launcher only sends requests and renders the answers.

import http from "node:http";
import { userInfo } from "node:os";
import { join } from "node:path";

export type Kind = "document" | "pdf" | "image" | "audio" | "video" | "code";

export type Hit = {
  path: string;
  name: string;
  folder: string;
  root: string;
  kind: Kind;
  collection: "docs" | "code";
  score: number;
  z: number | null;
  cosine: number | null;
  semantic: boolean;
  keyword: number;
  weak: boolean;
  segment: string;
  loc: number | null;
  loc_end: number | null;
  line: number | null;
  snippet: string | null;
  context: string | null;
  size: number;
  modified: number;
  info: Record<string, string | number | boolean>;
  available: boolean;
};

export type IndexBrief = { phase: "idle" | "scanning" | "indexing"; total: number; done: number; error: string | null };

export type SearchReply = {
  superseded?: boolean;
  hits: Hit[];
  terms: string[];
  took_ms: number;
  total?: number;
  collection: "docs" | "code";
  semantic: { ok: boolean; used: boolean; error: string | null };
  index: IndexBrief;
};

export type CollectionCounts = {
  files: number;
  indexed: number;
  pending: number;
  failed: number;
  kinds: Record<string, { files: number; indexed: number }>;
};

export type Status = {
  index: IndexBrief & {
    failed: number;
    current: string | null;
    started_at: number | null;
    finished_at: number | null;
    eta_seconds?: number | null;
    last_scan: null | {
      added: number;
      changed: number;
      removed: number;
      moved: number;
      unavailable: string[];
      at: number;
    };
  };
  collections: Record<string, CollectionCounts>;
  vectors: number;
  roots: string[];
  code_roots: string[];
  model: {
    id: string;
    device: string;
    query_encoder: string;
    index_encoder: string;
    query_error: string | null;
  };
  memory: { vectors_loaded: number };
  state_dir: string;
};

export type Failure = { path: string; kind: Kind; error: string; attempts: number };

/** The service is not there, or did not give a usable answer. `message` is written for the user. */
export class ServiceError extends Error {
  constructor(message: string, readonly unreachable = false) {
    super(message);
  }
}

export function socketPath(): string {
  const runtime = process.env.XDG_RUNTIME_DIR || `/run/user/${userInfo().uid}`;
  return join(runtime, "semsearch", "daemon.sock");
}

function request<T>(method: "GET" | "POST", path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const payload = body === undefined ? undefined : Buffer.from(JSON.stringify(body));
    const call = http.request(
      {
        socketPath: socketPath(),
        path,
        method,
        signal,
        timeout: 60_000,
        headers: payload ? { "Content-Type": "application/json", "Content-Length": payload.length } : {},
      },
      (response) => {
        const chunks: Buffer[] = [];
        response.on("data", (chunk: Buffer) => chunks.push(chunk));
        response.on("end", () => {
          let parsed: any;
          try {
            parsed = JSON.parse(Buffer.concat(chunks).toString("utf8"));
          } catch {
            reject(new ServiceError("The search service sent an answer that could not be read."));
            return;
          }
          if (response.statusCode !== 200) {
            reject(new ServiceError(parsed?.error ?? `The search service answered with status ${response.statusCode}.`));
            return;
          }
          resolve(parsed as T);
        });
        response.on("error", (error) => reject(new ServiceError(error.message)));
      },
    );
    call.on("timeout", () => call.destroy(new Error("timeout")));
    call.on("error", (error: NodeJS.ErrnoException) => {
      if (error.name === "AbortError") {
        reject(error);
      } else if (error.code === "ENOENT" || error.code === "ECONNREFUSED") {
        reject(new ServiceError("The search service is not running (systemctl --user status semsearch).", true));
      } else if (error.message === "timeout") {
        reject(new ServiceError("The search service did not answer within a minute."));
      } else {
        reject(new ServiceError(`Cannot reach the search service: ${error.message}`, true));
      }
    });
    call.end(payload);
  });
}

export type SearchRequest = { query: string; kinds: string[]; session: string; seq: number; limit?: number };

export const search = (body: SearchRequest, signal?: AbortSignal) =>
  request<SearchReply>("POST", "/search", { typing: true, limit: 40, ...body }, signal);
export const status = (signal?: AbortSignal) => request<Status>("GET", "/status", undefined, signal);
export const failures = () => request<{ failures: Failure[] }>("GET", "/failures");
export const prewarm = () => request<{ ok: boolean }>("POST", "/prewarm", {});
export const startIndex = (retryFailed = false) =>
  request<{ started: boolean; queued: boolean }>("POST", "/index", { retry_failed: retryFailed });
export const stopIndex = () => request<{ ok: boolean }>("POST", "/index/stop", {});
export const preview = (path: string, loc: number | null, signal?: AbortSignal) =>
  request<{ image: string | null; error?: string }>("POST", "/preview", { path, loc }, signal);
