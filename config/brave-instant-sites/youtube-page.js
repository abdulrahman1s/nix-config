// Runs in YouTube's own page. The app asks for the home feed with one request.
// If the last answer for this account is only minutes old, it gets that one at
// once. Otherwise the new one, which arrives while a picture of the last page
// is still on the screen (youtube-picture.js). What is on the page is never
// changed afterwards: that looks like it refreshes by itself.
(() => {
  const MUSIC = location.host === "music.youtube.com";
  const HOME = MUSIC ? "FEmusic_home" : "FEwhat_to_watch";
  const GRID = MUSIC ? "ytmusic-browse-response ytmusic-section-list-renderer" : 'ytd-browse[page-subtype="home"] ytd-rich-grid-renderer';
  const PATIENCE = 4000;
  const send = window.fetch;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const say = (type, detail) => document.dispatchEvent(new CustomEvent(`instant-sites:${type}`, { detail }));
  const heard = (type, ms) => new Promise((resolve) => {
    document.addEventListener(`instant-sites:${type}`, ({ detail }) => resolve(detail), { once: true });
    setTimeout(resolve, ms);
  });

  // ── Whose page this is ───────────────────────────────────
  const config = (name) => window.ytcfg?.get?.(name);
  function account() {
    const loggedIn = config("LOGGED_IN");
    const sync = config("DATASYNC_ID");
    if (typeof loggedIn !== "boolean" || !sync) return null;
    return JSON.stringify([loggedIn, sync, config("SESSION_INDEX") ?? null, config("DELEGATED_SESSION_ID") ?? null]);
  }
  // Whether YouTube answered for the account the page is for. Undefined: it does
  // not say.
  function isOurs(answer) {
    const context = answer.responseContext ?? {};
    const app = context.mainAppWebResponseContext ?? {};
    const loggedIn = config("LOGGED_IN");
    const says = (context.serviceTrackingParams ?? []).flatMap(({ params }) => params ?? [])
      .find(({ key }) => key === "logged_in")?.value;
    if (says !== undefined && (says === "1") !== loggedIn) return false;
    if (app.loggedOut !== undefined && app.loggedOut === loggedIn) return false;
    if (says === undefined && app.loggedOut === undefined) return undefined;
    const ids = (sync) => String(sync).split("||").filter(Boolean).join();
    return !loggedIn || !app.datasyncId || ids(app.datasyncId) === ids(config("DATASYNC_ID"));
  }

  // ── The feed ─────────────────────────────────────────────
  const tab = (answer) => (answer.contents?.twoColumnBrowseResultsRenderer ?? answer.contents?.singleColumnBrowseResultsRenderer)
    ?.tabs?.[0]?.tabRenderer?.content;
  const feedOf = (answer) => (MUSIC ? tab(answer)?.sectionListRenderer : tab(answer)?.richGridRenderer);

  // Stores the feed as it is on the page, for the picture taken of it.
  let latest; // the answer it came with
  document.addEventListener("instant-sites:agree", ({ detail: id }) => {
    const contents = document.querySelector(GRID)?.data?.contents;
    if (!latest || latest.account !== account() || !contents?.length || location.pathname !== "/") return;
    const answer = JSON.parse(latest.body);
    feedOf(answer).contents = contents;
    say("keep", JSON.stringify({ ...latest, body: JSON.stringify(answer), id }));
  });

  // ── The request ──────────────────────────────────────────
  // Another account or none: never show the stored feed, start over online.
  async function leave() {
    const left = heard("left", 3000);
    say("leave");
    await left;
    const last = Number(sessionStorage.getItem("instant-sites:left"));
    if (Date.now() - last < 60e3) return;
    sessionStorage.setItem("instant-sites:left", Date.now());
    location.reload();
  }

  // The text of the answer, if it is good and for this account.
  async function read(request, who) {
    const response = await request;
    if (response.status === 401 || response.status === 403) return { foreign: true };
    if (!response.ok) return {};
    const body = await response.text();
    const answer = JSON.parse(body);
    const ours = isOurs(answer);
    if (ours === false || account() !== who) return { foreign: true };
    return ours && feedOf(answer)?.contents?.length ? { body } : {};
  }

  // The body is compressed by YouTube.
  async function asksForHome(request) {
    let { body } = request.clone();
    if (request.headers.get("content-encoding") === "gzip") body = body.pipeThrough(new DecompressionStream("gzip"));
    const asked = await new Response(body).json();
    return asked.browseId === HOME && !asked.params && !asked.continuation;
  }

  async function home(request) {
    const who = account();
    if (!who || !await asksForHome(request).catch(() => false)) return send(request);
    const online = send(request);
    online.catch(() => {});
    const answer = heard("answer", 250);
    say("ask", who);
    const stored = JSON.parse(await answer || "{}");
    const fresh = read(online.then((response) => response.clone()), who).catch(() => ({}));
    if (!stored.body) {
      if (stored.on) fresh.then(({ body }) => { if (body) latest = { account: who, body, time: Date.now() }; });
      return online;
    }
    fresh.then(({ foreign }) => { if (foreign) leave(); });
    const { foreign, body } = stored.old ? await Promise.race([fresh, sleep(PATIENCE).then(() => ({}))]) : {};
    if (foreign) return online; // the page is loaded again
    latest = body ? { account: who, body, time: Date.now() } : { account: who, body: stored.body, time: stored.time };
    return new Response(latest.body, { headers: { "content-type": "application/json; charset=UTF-8" } });
  }

  let first = location.pathname === "/";
  window.fetch = function fetch(input, init) {
    if (first) {
      const url = new URL(input?.url ?? input, location.href);
      if (url.origin === location.origin && url.pathname === "/youtubei/v1/browse") {
        first = false;
        if (location.pathname === "/") return home(new Request(input, init));
      }
    }
    return send.apply(this, arguments);
  };

  // ── Once the page is quiet ───────────────────────────────
  addEventListener("load", async () => {
    await sleep(1500);
    if (!account()) return;
    // A page from the network has its feed inside.
    if (!MUSIC && location.pathname === "/" && window.ytInitialData && isOurs(ytInitialData) && feedOf(ytInitialData)?.contents?.length > 3) {
      latest = { account: account(), body: JSON.stringify(ytInitialData), time: Date.now() };
    }
    say("ready", JSON.stringify({
      loggedIn: String(config("LOGGED_IN")),
      sync: config("DATASYNC_ID"),
      index: config("SESSION_INDEX") === undefined ? null : String(config("SESSION_INDEX")),
    }));
  }, { once: true });
})();
