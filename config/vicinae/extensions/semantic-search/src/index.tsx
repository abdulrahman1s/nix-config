import { useCallback, useEffect, useState } from "react";
import { Action, ActionPanel, Color, Icon, Keyboard, List, showToast, Toast } from "@vicinae/api";
import * as daemon from "./daemon";
import type { Failure } from "./daemon";
import { clock, count, kindIcon, tilde } from "./format";
import { reveal } from "./open";
import { useStatus } from "./status";

async function act(title: string, work: () => Promise<unknown>, after: () => void): Promise<void> {
  try {
    await work();
    await showToast({ style: Toast.Style.Success, title });
    after();
  } catch (failure) {
    await showToast({ style: Toast.Style.Failure, title: "The search service refused", message: String((failure as Error).message) });
  }
}

/** Indexing progress, what the index holds, and the files that could not be read. */
export default function IndexView() {
  const { state, error, refresh } = useStatus();
  const [failed, setFailed] = useState<Failure[]>([]);
  const failedCount = state ? Object.values(state.collections).reduce((sum, entry) => sum + entry.failed, 0) : 0;

  useEffect(() => {
    daemon.failures().then((reply) => setFailed(reply.failures)).catch(() => undefined);
  }, [failedCount, state?.index.phase]);

  const start = useCallback(() => act("Looking for changed files", () => daemon.startIndex(false), refresh), [refresh]);
  const retry = useCallback(() => act("Trying the failed files again", () => daemon.startIndex(true), refresh), [refresh]);
  const stop = useCallback(() => act("Indexing will stop after the current files", () => daemon.stopIndex(), refresh), [refresh]);

  const actions = (
    <ActionPanel>
      <Action title="Look for Changed Files Now" icon={Icon.ArrowClockwise} shortcut={Keyboard.Shortcut.Common.Refresh} onAction={start} />
      {failedCount > 0 && <Action title="Try Failed Files Again" icon={Icon.Bolt} onAction={retry} />}
      {state && state.index.phase !== "idle" && <Action title="Stop Indexing" icon={Icon.Stop} style="destructive" onAction={stop} />}
    </ActionPanel>
  );

  if (error && !state) {
    return (
      <List navigationTitle="Semantic Search Index">
        <List.EmptyView
          icon={{ source: Icon.Warning, tintColor: Color.Red }}
          title={error.unreachable ? "The search service is not running" : "The search service did not answer"}
          description={error.message}
        />
      </List>
    );
  }
  if (!state) {
    return <List navigationTitle="Semantic Search Index" isLoading />;
  }

  const index = state.index;
  const scan = index.last_scan;
  const working = index.phase !== "idle";
  const progress =
    index.phase === "indexing"
      ? `Indexing ${count(index.done)} of ${count(index.total)} files`
      : index.phase === "scanning"
        ? "Looking for changed files…"
        : "Up to date";
  const remaining = index.phase === "indexing" && index.eta_seconds != null ? `about ${clock(index.eta_seconds)} left` : undefined;

  return (
    <List navigationTitle="Semantic Search Index" isLoading={working} filtering={false} searchBarPlaceholder="Index status">
      <List.Section title="Indexing">
        <List.Item
          id="progress"
          title={progress}
          subtitle={working ? [remaining, index.current ? tilde(index.current) : undefined].filter(Boolean).join(" · ") : undefined}
          icon={working ? Icon.Hourglass : { source: Icon.CheckCircle, tintColor: Color.Green }}
          accessories={index.failed > 0 ? [{ tag: { value: `${index.failed} failed in this pass`, color: Color.Orange } }] : []}
          actions={actions}
        />
        {index.error && (
          <List.Item id="error" title="Stopped with an error" subtitle={index.error} icon={{ source: Icon.Warning, tintColor: Color.Red }} actions={actions} />
        )}
        {scan && (
          <List.Item
            id="scan"
            title={`Last scan: ${scan.added} new, ${scan.changed} changed, ${scan.moved} moved, ${scan.removed} removed`}
            icon={Icon.Clock}
            accessories={[{ text: new Date(scan.at * 1000) }]}
            actions={actions}
          />
        )}
        {(scan?.unavailable ?? []).map((root) => (
          <List.Item key={root} id={`away-${root}`} title={`${tilde(root)} is not available`} subtitle="its index is kept until it is back" icon={{ source: Icon.Warning, tintColor: Color.Orange }} actions={actions} />
        ))}
      </List.Section>

      <List.Section title="Indexed" subtitle={`${count(state.vectors)} vectors`}>
        {Object.entries(state.collections).flatMap(([collection, entry]) =>
          Object.entries(entry.kinds).map(([kind, value]) => (
            <List.Item
              key={`${collection}-${kind}`}
              id={`kind-${collection}-${kind}`}
              title={`${count(value.indexed)} of ${count(value.files)}`}
              subtitle={collection === "code" ? "source files (code:)" : `${kind} files`}
              icon={kindIcon[kind as keyof typeof kindIcon] ?? Icon.BlankDocument}
              actions={actions}
            />
          )),
        )}
        {Object.keys(state.collections).length === 0 && (
          <List.Item id="nothing" title="Nothing indexed yet" subtitle="start the first pass with “Look for Changed Files Now”" icon={Icon.Hourglass} actions={actions} />
        )}
      </List.Section>

      <List.Section title="Folders">
        {state.roots.map((root) => (
          <List.Item key={root} id={`root-${root}`} title={tilde(root)} subtitle="documents, pictures, audio and video" icon={Icon.Folder} actions={actions} />
        ))}
        {state.code_roots.map((root) => (
          <List.Item key={root} id={`code-${root}`} title={tilde(root)} subtitle="source code" icon={Icon.Code} actions={actions} />
        ))}
      </List.Section>

      <List.Section title="Model">
        <List.Item
          id="model"
          title={state.model.id}
          subtitle={`indexes on the ${state.model.device === "gpu" ? "GPU" : "CPU"}, answers queries on the CPU`}
          icon={Icon.Stars}
          accessories={[{ text: `query encoder ${state.model.query_encoder}` }]}
          actions={actions}
        />
        {state.model.query_error && (
          <List.Item id="model-error" title="Semantic search is not working" subtitle={state.model.query_error} icon={{ source: Icon.Warning, tintColor: Color.Red }} actions={actions} />
        )}
      </List.Section>

      {failed.length > 0 && (
        <List.Section title="Could Not Be Read" subtitle={`${count(failedCount)} files`}>
          {failed.map((failure) => (
            <List.Item
              key={failure.path}
              id={`failed-${failure.path}`}
              title={failure.path.slice(failure.path.lastIndexOf("/") + 1)}
              subtitle={failure.error}
              icon={{ source: Icon.Warning, tintColor: Color.Orange }}
              accessories={[{ text: tilde(failure.path.slice(0, failure.path.lastIndexOf("/"))) }]}
              actions={
                <ActionPanel>
                  <Action title="Reveal in File Manager" icon={Icon.Finder} onAction={() => reveal(failure.path)} />
                  <Action.CopyToClipboard title="Copy Path" content={failure.path} shortcut={Keyboard.Shortcut.Common.CopyPath} />
                  <Action.CopyToClipboard title="Copy Error" content={failure.error} />
                  <Action title="Try Failed Files Again" icon={Icon.Bolt} onAction={retry} />
                </ActionPanel>
              }
            />
          ))}
        </List.Section>
      )}
    </List>
  );
}
