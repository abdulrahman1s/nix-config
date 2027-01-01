const switches = [...document.querySelectorAll("input")];
const stored = document.querySelector("#stored");
const clearButton = document.querySelector("#clear");

async function render() {
  const all = await chrome.storage.local.get(null);
  for (const input of switches) input.checked = !all.off?.[input.name];
  const feeds = Object.keys(all).filter((key) => key.startsWith("feed:"));
  const size = feeds.reduce((sum, key) => sum + all[key].body.length, 0);
  stored.textContent = feeds.length ? `${(size / 1e6).toFixed(1)} MB of home feeds stored` : "Nothing stored";
  clearButton.disabled = !feeds.length;
}

for (const input of switches) {
  input.addEventListener("change", async () => {
    const { off = {} } = await chrome.storage.local.get("off");
    await chrome.storage.local.set({ off: { ...off, [input.name]: !input.checked } });
    await chrome.runtime.sendMessage({ type: "switched" });
    await render();
  });
}
clearButton.addEventListener("click", async () => {
  await chrome.runtime.sendMessage({ type: "clear" });
  await render();
});
render();
