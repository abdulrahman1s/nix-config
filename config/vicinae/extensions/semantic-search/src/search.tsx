import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { pathToFileURL } from "node:url";
import { type ReactElement, useCallback, useEffect, useRef, useState } from "react";
import { Action, ActionPanel, Color, Icon, Keyboard, List, showToast, Toast } from "@vicinae/api";
import * as daemon from "./daemon";
import type { Hit, SearchReply, Status } from "./daemon";
import { clock, count, highlight, kindIcon, kindTitle, language, matchedBy, openTitle, place, size, tilde } from "./format";
import IndexView from "./index";
import { openHit, reveal } from "./open";
import { useStatus } from "./status";

// Long enough to skip the keystrokes of a word being typed, short enough to feel immediate.
const DEBOUNCE_MS = 140;

const FILTERS: { value: string; title: string; kinds: string[] }[] = [
  { value: "all", title: "All Files", kinds: [] },
  { value: "document", title: "Documents", kinds: ["document"] },
  { value: "pdf", title: "PDFs", kinds: ["pdf"] },
  { value: "image", title: "Pictures & Screenshots", kinds: ["image"] },
  { value: "audio", title: "Audio", kinds: ["audio"] },
  { value: "video", title: "Video", kinds: ["video"] },
  { value: "code", title: "Source Code", kinds: ["code"] },
];

type Result = { reply?: SearchReply; error?: daemon.ServiceError; loading: boolean };

/** Runs searches for what is typed: debounced, with obsolete requests cancelled and their answers ignored. */
function useSearch(text: string, filter: string): Result {
  const [result, setResult] = useState<Result>({ loading: false });
  const session = useRef(randomUUID());
  const sequence = useRef(0);
  const controller = useRef<AbortController | null>(null);

  useEffect(() => {
    // Every change makes the request before it obsolete, whether it is waiting, in flight or answered late.
    const mine = ++sequence.current;
    controller.current?.abort();
    controller.current = null;
    if (!text.trim()) {
      setResult({ loading: false });
      return;
    }
    setResult((previous) => ({ ...previous, loading: true }));
    const timer = setTimeout(async () => {
      const abort = new AbortController();
      controller.current = abort;
      try {
        const kinds = FILTERS.find((entry) => entry.value === filter)?.kinds ?? [];
        const reply = await daemon.search({ query: text, kinds, session: session.current, seq: mine }, abort.signal);
        if (mine !== sequence.current || reply.superseded) return;
        setResult({ reply, loading: false });
      } catch (error) {
        if (mine !== sequence.current || abort.signal.aborted) return;
        const failure = error instanceof daemon.ServiceError ? error : new daemon.ServiceError(String(error));
        setResult({ error: failure, loading: false });
      }
    }, DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [text, filter]);

  useEffect(() => () => controller.current?.abort(), []);
  return result;
}

/** A picture of what the selected hit points at (a PDF page, a video frame, the image), fetched on demand. */
function usePreview(hit: Hit | undefined): string | undefined {
  const [images, setImages] = useState<Record<string, string | null>>({});
  const key = hit ? previewKey(hit) : undefined;
  useEffect(() => {
    if (!hit || !key || key in images || !hit.available) return;
    if (hit.kind !== "image" && hit.kind !== "pdf" && hit.kind !== "video") return;
    const abort = new AbortController();
    const loc = hit.kind === "video" && hit.segment !== "frame" ? hit.loc ?? 0 : hit.loc;
    daemon
      .preview(hit.path, loc, abort.signal)
      .then((reply) => setImages((previous) => ({ ...previous, [key]: reply.image })))
      .catch(() => undefined);
    return () => abort.abort();
  }, [key]);
  return key ? images[key] ?? undefined : undefined;
}

const previewKey = (hit: Hit) => `${hit.path}\n${hit.loc ?? ""}`;
const hitId = (hit: Hit) => `${hit.path}\n${hit.segment}\n${hit.loc ?? ""}`;

function detailMarkdown(hit: Hit, terms: string[], image: string | undefined): string {
  const parts: string[] = [];
  if (!hit.available) parts.push("> This file is not available right now. Its folder may not be mounted.");
  if (image) parts.push(`![${hit.name}](${pathToFileURL(image).href})`);
  if (hit.kind === "code" && hit.context) {
    parts.push("```" + language(hit.path) + "\n" + hit.context.replace(/```/g, "` ` `") + "\n```");
  } else if (hit.context) {
    parts.push(highlight(hit.context, terms));
  } else if (hit.snippet) {
    parts.push(highlight(hit.snippet, terms));
  } else if (hit.kind === "audio" || (hit.kind === "video" && hit.segment === "audio")) {
    const until = hit.loc_end != null ? ` to ${clock(hit.loc_end)}` : "";
    parts.push(`Matched by its sound, from ${clock(hit.loc ?? 0)}${until}.`);
  }
  return parts.join("\n\n");
}

function HitDetail({ hit, terms, image }: { hit: Hit; terms: string[]; image: string | undefined }) {
  const where = place(hit);
  const info = hit.info;
  return (
    <List.Item.Detail
      markdown={detailMarkdown(hit, terms, image)}
      metadata={
        <List.Item.Detail.Metadata>
          <List.Item.Detail.Metadata.Label title="Folder" text={tilde(hit.folder)} />
          {where && <List.Item.Detail.Metadata.Label title="Match at" text={where} />}
          <List.Item.Detail.Metadata.Label title="Matched by" text={matchedBy(hit)} />
          <List.Item.Detail.Metadata.Label title="Type" text={kindTitle[hit.kind]} />
          {typeof info.pages === "number" && <List.Item.Detail.Metadata.Label title="Pages" text={String(info.pages)} />}
          {typeof info.duration === "number" && (
            <List.Item.Detail.Metadata.Label title="Duration" text={clock(info.duration)} />
          )}
          {typeof info.width === "number" && typeof info.height === "number" && (
            <List.Item.Detail.Metadata.Label title="Dimensions" text={`${info.width} × ${info.height}`} />
          )}
          <List.Item.Detail.Metadata.Label title="Size" text={size(hit.size)} />
          <List.Item.Detail.Metadata.Label title="Modified" text={new Date(hit.modified * 1000).toLocaleString()} />
        </List.Item.Detail.Metadata>
      }
    />
  );
}

function HitActions({ hit, onReindex }: { hit: Hit; onReindex: () => void }) {
  return (
    <ActionPanel>
      <ActionPanel.Section>
        <Action title={openTitle(hit)} icon={kindIcon[hit.kind]} onAction={() => openHit(hit)} />
        <Action title="Reveal in File Manager" icon={Icon.Finder} onAction={() => reveal(hit.path)} />
        <Action.CopyToClipboard title="Copy Path" content={hit.path} shortcut={Keyboard.Shortcut.Common.CopyPath} />
      </ActionPanel.Section>
      <ActionPanel.Section>
        <Action.Open title="Open with Default Application" target={hit.path} shortcut={Keyboard.Shortcut.Common.Open} />
        <Action.OpenWith title="Open With…" path={hit.path} />
        <Action.CopyToClipboard title="Copy File Name" content={hit.name} />
        {hit.snippet && <Action.CopyToClipboard title="Copy Matched Text" content={hit.context ?? hit.snippet} />}
      </ActionPanel.Section>
      <IndexActions onReindex={onReindex} />
    </ActionPanel>
  );
}

function IndexActions({ onReindex }: { onReindex: () => void }) {
  return (
    <ActionPanel.Section>
      <Action.Push title="Show Index Status" icon={Icon.HardDrive} target={<IndexView />} />
      <Action
        title="Look for Changed Files Now"
        icon={Icon.ArrowClockwise}
        shortcut={Keyboard.Shortcut.Common.Refresh}
        onAction={onReindex}
      />
    </ActionPanel.Section>
  );
}

function progressTitle(state: Status | undefined): string | undefined {
  const index = state?.index;
  if (!index || index.phase === "idle") return undefined;
  if (index.phase === "scanning") return "Looking for changed files…";
  return `Indexing ${count(index.done)} of ${count(index.total)} files`;
}

function HitItem({ hit, terms, image, onReindex }: { hit: Hit; terms: string[]; image?: string; onReindex: () => void }) {
  const where = place(hit);
  const accessories: List.Item.Accessory[] = [];
  if (!hit.available) accessories.push({ tag: { value: "not available", color: Color.Orange } });
  if (where) accessories.push({ tag: where });
  return (
    <List.Item
      id={hitId(hit)}
      title={hit.name}
      icon={hit.available ? { fileIcon: hit.path } : Icon.Warning}
      accessories={accessories}
      detail={<HitDetail hit={hit} terms={terms} image={image} />}
      actions={<HitActions hit={hit} onReindex={onReindex} />}
    />
  );
}

export default function SearchCommand() {
  const [text, setText] = useState("");
  const [filter, setFilter] = useState("all");
  const [selected, setSelected] = useState<string | undefined>();
  const { reply, error, loading } = useSearch(text, filter);
  const { state, error: statusError, refresh } = useStatus();

  // Start the query encoder while the first words are typed: it loads in about a second.
  useEffect(() => {
    daemon.prewarm().catch(() => undefined);
  }, []);

  const reindex = useCallback(async () => {
    try {
      const started = await daemon.startIndex();
      await showToast({ style: Toast.Style.Success, title: started.started ? "Looking for changed files" : "Another pass is queued" });
      refresh();
    } catch (failure) {
      await showToast({ style: Toast.Style.Failure, title: "Could not start indexing", message: String((failure as Error).message) });
    }
  }, [refresh]);

  const hits = reply?.hits ?? [];
  const strong = hits.filter((hit) => !hit.weak);
  const weak = hits.filter((hit) => hit.weak);
  const current = hits.find((hit) => hitId(hit) === selected) ?? hits[0];
  const image = usePreview(current);
  const terms = reply?.terms ?? [];
  const typed = text.trim().length > 0;
  const progress = progressTitle(state);
  const vectors = state?.vectors ?? 0;
  const indexError = state?.index.error ?? reply?.index.error;

  const notices: ReactElement[] = [];
  if (typed && reply && !reply.semantic.ok) {
    // Keyword matches must never pass for semantic results: say so, with the reason.
    notices.push(
      <List.Item
        key="no-semantic"
        id="notice-no-semantic"
        title="Semantic search failed"
        icon={{ source: Icon.Warning, tintColor: Color.Red }}
        detail={
          <List.Item.Detail
            markdown={`## Semantic search is unavailable\n\nThe embedding model did not answer, so the results below are exact-word matches only. Pictures, sound and video cannot be found this way.\n\n**Reason:** ${reply.semantic.error ?? "unknown"}\n\nThe service log has more: \`journalctl --user -u semsearch\`.`}
          />
        }
        actions={<ActionPanel><IndexActions onReindex={reindex} /></ActionPanel>}
      />,
    );
  }
  if (typed && reply && state && vectors === 0 && reply.semantic.ok) {
    notices.push(
      <List.Item
        key="empty-index"
        id="notice-empty-index"
        title="Nothing indexed yet"
        icon={{ source: Icon.Hourglass, tintColor: Color.Orange }}
        detail={
          <List.Item.Detail
            markdown={`## Nothing has been indexed yet\n\nThe index holds no vectors, so nothing can match by meaning. ${progress ?? "Start the first pass with “Look for Changed Files Now”."} Results appear as files are indexed.`}
          />
        }
        actions={<ActionPanel><IndexActions onReindex={reindex} /></ActionPanel>}
      />,
    );
  }
  if (typed && indexError) {
    notices.push(
      <List.Item
        key="index-error"
        id="notice-index-error"
        title="Indexing stopped"
        icon={{ source: Icon.Warning, tintColor: Color.Orange }}
        detail={<List.Item.Detail markdown={`## Indexing stopped\n\n${indexError}\n\nFiles indexed before the error stay searchable.`} />}
        actions={<ActionPanel><IndexActions onReindex={reindex} /></ActionPanel>}
      />,
    );
  }

  // A search that failed, or (before anything is typed) a service that is not there at all.
  const failure = error ?? (!typed && !state ? statusError : undefined);
  const showDetail = !failure && typed && (hits.length > 0 || notices.length > 0);
  return (
    <List
      filtering={false}
      isLoading={loading}
      isShowingDetail={showDetail}
      searchText={text}
      onSearchTextChange={setText}
      onSelectionChange={(id) => setSelected(id ?? undefined)}
      navigationTitle={progress ? `Search Files · ${progress}` : "Search Files"}
      searchBarPlaceholder="Describe what you are looking for…"
      searchBarAccessory={
        <List.Dropdown tooltip="File type" value={filter} onChange={setFilter}>
          {FILTERS.map((entry) => (
            <List.Dropdown.Item key={entry.value} title={entry.title} value={entry.value} />
          ))}
        </List.Dropdown>
      }
    >
      {failure ? (
        <List.EmptyView
          icon={{ source: Icon.Warning, tintColor: Color.Red }}
          title={failure.unreachable ? "The search service is not running" : "Search failed"}
          description={failure.message}
          actions={
            <ActionPanel>
              {failure.unreachable && (
                <Action title="Start the Search Service" icon={Icon.Play} onAction={() => startService(refresh)} />
              )}
              <IndexActions onReindex={reindex} />
            </ActionPanel>
          }
        />
      ) : !typed ? (
        <Overview state={state} progress={progress} onReindex={reindex} />
      ) : (
        <>
          {notices.length > 0 && <List.Section title="Attention">{notices}</List.Section>}
          <List.Section title={reply?.collection === "code" ? "Code" : "Results"} subtitle={progress}>
            {strong.map((hit) => (
              <HitItem key={hitId(hit)} hit={hit} terms={terms} image={current === hit ? image : undefined} onReindex={reindex} />
            ))}
          </List.Section>
          {weak.length > 0 && (
            <List.Section title="Weaker Matches">
              {weak.map((hit) => (
                <HitItem key={hitId(hit)} hit={hit} terms={terms} image={current === hit ? image : undefined} onReindex={reindex} />
              ))}
            </List.Section>
          )}
          {reply && hits.length === 0 && notices.length === 0 && (
            <List.EmptyView
              icon={Icon.MagnifyingGlass}
              title="Nothing found"
              description={
                progress
                  ? `${progress}. Files not indexed yet cannot be found.`
                  : reply.collection === "code"
                    ? "No source code matches. Remove code: to search documents and media."
                    : "No file stands out for these words. Start with code: to search source code."
              }
              actions={<ActionPanel><IndexActions onReindex={reindex} /></ActionPanel>}
            />
          )}
        </>
      )}
    </List>
  );
}

function startService(onStarted: () => void): void {
  const failed = (message: string) => showToast({ style: Toast.Style.Failure, title: "Could not start the search service", message });
  const child = spawn("systemctl", ["--user", "start", "semsearch.service", "semsearch-scan.timer"], { stdio: "ignore" });
  child.once("error", (error) => failed(error.message));
  child.once("exit", (code) => {
    if (code !== 0) {
      failed("see: systemctl --user status semsearch");
      return;
    }
    showToast({ style: Toast.Style.Success, title: "Search service started" });
    setTimeout(onStarted, 800);
  });
}

/** What is shown before anything is typed: the state of the index, and how to ask. */
function Overview({ state, progress, onReindex }: { state?: Status; progress?: string; onReindex: () => void }) {
  if (!state) {
    return <List.EmptyView icon={Icon.MagnifyingGlass} title="Search files by what is in them" description="Describe a document, a picture, a recording or a video." />;
  }
  const docs = state.collections.docs;
  const code = state.collections.code;
  const failed = (docs?.failed ?? 0) + (code?.failed ?? 0);
  const actions = <ActionPanel><IndexActions onReindex={onReindex} /></ActionPanel>;
  const kinds = docs ? Object.entries(docs.kinds).map(([kind, value]) => `${count(value.indexed)} ${kind}`).join(" · ") : "";
  return (
    <>
      <List.Section title="Index">
        <List.Item
          id="overview-index"
          title={progress ?? "Index is up to date"}
          subtitle={state.index.phase === "indexing" && state.index.eta_seconds != null ? `about ${Math.ceil(state.index.eta_seconds / 60)} min left` : undefined}
          icon={state.index.phase === "idle" ? { source: Icon.CheckCircle, tintColor: Color.Green } : Icon.Hourglass}
          accessories={[{ text: `${count(state.vectors)} vectors` }]}
          actions={actions}
        />
        {state.index.error && (
          <List.Item id="overview-error" title="Indexing stopped with an error" subtitle={state.index.error} icon={{ source: Icon.Warning, tintColor: Color.Red }} actions={actions} />
        )}
        {state.model.query_error && (
          <List.Item id="overview-model" title="Semantic search is not working" subtitle={state.model.query_error} icon={{ source: Icon.Warning, tintColor: Color.Red }} actions={actions} />
        )}
        <List.Item id="overview-docs" title={`${count(docs?.indexed ?? 0)} of ${count(docs?.files ?? 0)} files indexed`} subtitle={kinds} icon={Icon.Folder} actions={actions} />
        <List.Item id="overview-code" title={`${count(code?.indexed ?? 0)} of ${count(code?.files ?? 0)} source files indexed`} subtitle="search them with code:" icon={Icon.Code} actions={actions} />
        {failed > 0 && (
          <List.Item id="overview-failed" title={`${count(failed)} files could not be read`} subtitle="open the index status for the reasons" icon={{ source: Icon.Warning, tintColor: Color.Orange }} actions={actions} />
        )}
        {(state.index.last_scan?.unavailable ?? []).map((root) => (
          <List.Item key={root} id={`overview-away-${root}`} title={`${tilde(root)} is not available`} subtitle="its index is kept until it is back" icon={{ source: Icon.Warning, tintColor: Color.Orange }} actions={actions} />
        ))}
      </List.Section>
      <List.Section title="How to Ask">
        <List.Item id="tip-meaning" title="the receipt from the Italian restaurant" subtitle="describe it: documents, scans, pictures, sound and video" icon={Icon.Stars} actions={actions} />
        <List.Item id="tip-code" title="code: retry a request with backoff" subtitle="source code, by what it does or by name" icon={Icon.Code} actions={actions} />
        <List.Item id="tip-exact" title={'"INV-2026-0187" ext:pdf'} subtitle="quotes require exact words; ext: and in: narrow the search" icon={Icon.MagnifyingGlass} actions={actions} />
      </List.Section>
    </>
  );
}
