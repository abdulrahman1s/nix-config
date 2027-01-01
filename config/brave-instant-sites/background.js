// YouTube's service worker keeps a copy of the empty app, but asks the network
// first and uses the copy only when that fails. The rule below makes exactly
// that one request fail. It cannot touch anything else: it matches the home
// page only, and only requests made by a service worker (tab -1), never the
// navigation itself. youtube-store.js turns it on once the copy is known to be
// good for the account in use.
const RULES = { "www.youtube.com": 1, "music.youtube.com": 2 };
const HOSTS = Object.keys(RULES);

function rule(host) {
  return {
    id: RULES[host],
    action: { type: "block" },
    condition: {
      urlFilter: `|https://${host}/|`,
      resourceTypes: ["xmlhttprequest", "other"],
      tabIds: [-1],
    },
  };
}

// Session rules are the only ones that can name a tab, so what was on is
// remembered and set again when Brave starts.
async function setArmed(host, on) {
  if (!(host in RULES)) return;
  const { off = {} } = await chrome.storage.local.get("off");
  on = on && !off.youtube;
  await chrome.storage.local.set({ [`armed:${host}`]: on });
  await chrome.declarativeNetRequest.updateSessionRules({
    removeRuleIds: [RULES[host]],
    addRules: on ? [rule(host)] : [],
  });
}

// Straight to the full address, which YouTube would only answer with after a
// round trip. Not a rules file in the manifest: Brave writes a compiled copy of
// that next to it, and does not load the extension from a read-only folder.
const ADDRESS = {
  id: 1,
  action: { type: "redirect", redirect: { url: "https://www.youtube.com/" } },
  condition: { urlFilter: "|https://youtube.com/|", resourceTypes: ["main_frame"] },
};

async function restore() {
  await chrome.declarativeNetRequest.updateDynamicRules({ removeRuleIds: [ADDRESS.id], addRules: [ADDRESS] });
  const stored = await chrome.storage.local.get(HOSTS.map((host) => `armed:${host}`));
  await Promise.all(HOSTS.map((host) => setArmed(host, stored[`armed:${host}`] === true)));
}

async function clear() {
  const all = await chrome.storage.local.get(null);
  await chrome.storage.local.remove(Object.keys(all).filter((key) => key.startsWith("feed:")));
  await Promise.all(HOSTS.map((host) => setArmed(host, false)));
  // YouTube's copy of the app has a picture of the home page (youtube-picture.js).
  // Its service worker fills that cache only when it is installed, so it goes
  // as well and is installed again on the next visit.
  await chrome.browsingData.remove({ origins: HOSTS.map((host) => `https://${host}`) }, { cacheStorage: true, serviceWorkers: true });
}

chrome.runtime.onStartup.addListener(restore);
chrome.runtime.onInstalled.addListener(restore);

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  const work = async () => {
    // From a page: only about its own host.
    if (sender.origin !== location.origin) {
      const { host } = new URL(sender.url);
      if (message.type === "arm") await setArmed(host, true);
      if (message.type === "disarm") await setArmed(host, false);
      return true;
    }
    if (message.type === "clear") await clear();
    if (message.type === "switched") {
      const { off = {} } = await chrome.storage.local.get("off");
      if (off.youtube) await clear();
    }
    return true;
  };
  work().then(reply, (error) => reply({ error: error.message }));
  return true;
});

// YouTube drops its copy when an account signs in or out; the page after that
// has to come from the network.
chrome.webNavigation.onBeforeNavigate.addListener(
  ({ url, frameId }) => { if (frameId === 0) setArmed(new URL(url).host, false); },
  { url: HOSTS.flatMap((hostEquals) => [
    ...["/signin", "/logout"].map((pathContains) => ({ hostEquals, pathContains })),
    { hostEquals, queryContains: "purge_shell" },
  ]) },
);

// The copy is gone although the rule is on: load the page normally instead of
// leaving an error page. The rule is off by then, so this cannot repeat.
chrome.webNavigation.onErrorOccurred.addListener(async ({ url, frameId, tabId, error }) => {
  const { host } = new URL(url);
  if (frameId !== 0 || error === "net::ERR_ABORTED") return;
  const key = `armed:${host}`;
  if (!(await chrome.storage.local.get(key))[key]) return;
  await setArmed(host, false);
  await chrome.tabs.update(tabId, { url });
}, { url: HOSTS.map((hostEquals) => ({ hostEquals, pathEquals: "/" })) });
