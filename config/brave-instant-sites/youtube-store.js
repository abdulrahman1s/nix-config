// Keeps the last home feed of this site for youtube-page.js, which runs in the
// page and cannot reach the extension's storage, and decides when YouTube's own
// copy of the app may be used (background.js).
(() => {
  const KEY = `feed:${location.host}`;
  const MAX_AGE = 3 * 24 * 60 * 60e3;
  const MAX_SIZE = 3e6;
  const FRESH = 15 * 60e3;
  const SHELL = "/app_shell_home";
  const SHELL_AGE = 60 * 60e3;
  const LEFT = `left:${location.host}`;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const say = (type, detail) => document.dispatchEvent(new CustomEvent(`instant-sites:${type}`, { detail }));
  const tell = (type) => chrome.runtime.sendMessage({ type }).catch(() => {});

  // Tells one sign-in from another without keeping anything of it: 32 bits of a
  // salted hash of the session cookie. Empty when signed out.
  async function signIn() {
    const cookie = document.cookie.match(/(?:^|; )(?:__Secure-3PAPISID|SAPISID)=([^;]+)/)?.[1];
    if (!cookie) return "";
    let { salt } = await chrome.storage.local.get("salt");
    if (!salt) {
      salt = crypto.randomUUID();
      await chrome.storage.local.set({ salt });
    }
    const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`${salt} ${cookie}`));
    return [...new Uint8Array(hash, 0, 4)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  const isOn = async () => !(await chrome.storage.local.get("off")).off?.youtube;
  // Read at once: it is there by the time the page asks.
  const opened = (async () => {
    const [on, stored, session] = await Promise.all([isOn(), chrome.storage.local.get(KEY), signIn(), instantPicture.arrived]);
    instantPicture.end(on ? session : null);
    let feed = stored[KEY];
    if (feed && (!on || feed.session !== session || Date.now() - feed.time > MAX_AGE)) {
      await chrome.storage.local.remove(KEY);
      feed = undefined;
    }
    return { on, feed };
  })();

  document.addEventListener("instant-sites:ask", async ({ detail: account }) => {
    let answer = {};
    try {
      const { on, feed } = await opened;
      const shown = instantPicture.feed();
      if (feed?.account === account) {
        // Old, or not what the picture shows: it only stands in when YouTube is slow.
        answer = { on, body: feed.body, time: feed.time, old: Date.now() - feed.time > FRESH || (shown !== undefined && shown !== feed.id) };
      } else answer = { on };
      if (feed && !answer.body) {
        instantPicture.end();
        await chrome.storage.local.remove(KEY);
      }
    } finally {
      say("answer", JSON.stringify(answer));
    }
  });

  document.addEventListener("instant-sites:keep", async ({ detail }) => {
    const { account, body, time, id } = JSON.parse(detail);
    if (body.length > MAX_SIZE || !await isOn()) return;
    await chrome.storage.local.set({ [KEY]: { account, body, session: await signIn(), time, id } });
  });

  // Signed out, expired or another account: forget everything, use the network.
  document.addEventListener("instant-sites:leave", async () => {
    await chrome.storage.local.remove(KEY);
    await chrome.storage.local.set({ [LEFT]: [...await leftToday(), Date.now()] });
    await tell("disarm");
    instantPicture.end();
    await dropShell();
    say("left");
  });

  // More than twice a day is not a change of account, but something about
  // YouTube that this does not know: then it stays out of the way.
  async function leftToday() {
    const times = (await chrome.storage.local.get(LEFT))[LEFT] ?? [];
    return times.filter((time) => Date.now() - time < 24 * 60 * 60e3);
  }

  async function dropShell() {
    for (const name of await caches.keys()) await (await caches.open(name)).delete(SHELL);
  }

  async function readShell() {
    const response = await caches.match(SHELL);
    return response && describe(await response.text(), response.headers);
  }
  function describe(html, headers) {
    const value = (name) => {
      const found = html.match(new RegExp(`"${name}":("(?:[^"\\\\]|\\\\.)*"|true|false|\\d+)`))?.[1];
      return found === undefined ? null : String(JSON.parse(found));
    };
    return {
      time: Date.parse(headers?.get("date")) || 0,
      loggedIn: value("LOGGED_IN"),
      sync: value("DATASYNC_ID"),
      index: value("SESSION_INDEX"),
    };
  }

  // Another one when the window has another size.
  let again = () => {};
  addEventListener("resize", () => again());
  async function picture(suits) {
    let timer;
    const take = async () => {
      if (!await isOn()) return;
      const id = crypto.randomUUID();
      if (!await instantPicture.keep(suits, await signIn(), id).catch(() => false)) return again(2000);
      // The feed is only stored together with a picture of it.
      say("agree", id);
      // YouTube may renew its copy right after, without the picture.
      for (const after of [4000, 15000, 60000]) setTimeout(async () => { if (!await instantPicture.isKept()) again(0); }, after);
    };
    again = (after = 1500) => {
      clearTimeout(timer);
      timer = setTimeout(take, after);
    };
    again(0);
  }

  // The page is up and said whose it is. Use YouTube's copy of the app from now
  // on if it belongs to the same account, and have YouTube renew it if it is old.
  document.addEventListener("instant-sites:ready", async ({ detail }) => {
    const page = JSON.parse(detail);
    const suits = (shell) => shell && shell.loggedIn === page.loggedIn && shell.sync === page.sync
      && (!shell.index || !page.index || shell.index === page.index);
    try {
      const registration = await navigator.serviceWorker.getRegistration();
      if (!await isOn() || !registration?.active || (await leftToday()).length > 2) return void await tell("disarm");
      // Otherwise the page is asked for by the browser itself, which the rule
      // must not and does not stop.
      await registration.navigationPreload.disable();
      let shell = await readShell();
      if (!suits(shell) || Date.now() - shell.time > SHELL_AGE) {
        const before = shell?.time ?? 0;
        if (shell && !suits(shell)) await tell("disarm");
        registration.active.postMessage({ type: "refresh_shell" });
        for (let tries = 0; tries < 15 && !(shell?.time > before); tries++) {
          await sleep(1000);
          shell = await readShell();
        }
      }
      // Signed in only counts while the cookie is there.
      const signedIn = Boolean(await signIn());
      const good = suits(shell) && (page.loggedIn === "true") === signedIn;
      await tell(good ? "arm" : "disarm");
      if (good) await picture((html) => suits(describe(html)));
    } catch {
      await tell("disarm");
    }
  });
})();
