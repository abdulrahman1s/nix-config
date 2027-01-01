// Puts a still picture of the home page at the start of YouTube's own copy of
// the app, so that it is on the screen before the app's code even runs, and
// takes it away once the real page is there. The picture is plain boxes, texts
// and images without any code. It lives and dies with that copy, which YouTube
// deletes when the account changes.
globalThis.instantPicture = (() => {
  const SHELL = "/app_shell_home";
  const TAG = "instant-page";
  const START = `<!--${TAG}-->`;
  const END = `<!--/${TAG}-->`;
  const SIZES = 3; // of windows
  const MAX_IMAGES = 1.2e6;
  const MUSIC = location.host === "music.youtube.com";
  const ITEMS = MUSIC
    ? "ytmusic-browse-response ytmusic-section-list-renderer :is(ytmusic-two-row-item-renderer, ytmusic-responsive-list-item-renderer)"
    : 'ytd-browse[page-subtype="home"] ytd-rich-grid-renderer ytd-rich-item-renderer';
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const escape = (value) => String(value).replace(/[&<>"]/g, (sign) => `&#${sign.charCodeAt(0)};`);
  const px = (value) => `${Math.round(value * 100) / 100}px`;

  const onScreen = (box) => box.width > 0 && box.height > 0 && box.bottom > 0 && box.top < innerHeight && box.right > 0 && box.left < innerWidth;
  const isTop = () => {
    for (let element = document.querySelector(ITEMS); element; element = element.parentElement) if (element.scrollTop > 0) return false;
    return scrollY === 0;
  };
  const isThere = () => {
    const items = [...document.querySelectorAll(ITEMS)].filter((item) => onScreen(item.getBoundingClientRect()));
    if (!items.length) return false;
    const images = [...document.images].filter((image) => onScreen(image.getBoundingClientRect()));
    return images.every((image) => image.complete)
      && items.every((item) => [...item.querySelectorAll("img")].some((image) => image.naturalWidth > 0));
  };

  // YouTube puts its icons into their places one by one, well after the rest.
  const ICONS = "yt-icon, yt-icon-shape, .ytIconWrapperHost";
  const missing = () => {
    const places = [...document.querySelectorAll(ICONS)].filter((place) => !place.closest(TAG) && onScreen(place.getBoundingClientRect()));
    if (!places.length) return Infinity;
    return places.filter((place) => !(place.shadowRoot ?? place).querySelector("svg > *, img")).length;
  };
  const hasChips = () => [...document.querySelectorAll("yt-chip-cloud-chip-renderer, ytmusic-chip-cloud-chip-renderer")]
    .some((chip) => onScreen(chip.getBoundingClientRect()));

  // ── Taking it ────────────────────────────────────────────
  async function dataUrl(blob) {
    const reader = new FileReader();
    reader.readAsDataURL(blob);
    await new Promise((resolve) => { reader.onloadend = resolve; });
    return reader.result;
  }

  // Only as large as it is shown.
  async function shrink(image, box) {
    const response = await fetch(image.currentSrc || image.src, { credentials: "omit", cache: "force-cache" });
    if (!response.ok) return null;
    const blob = await response.blob();
    if (blob.type.startsWith("image/svg")) return blob.size < 5e4 ? dataUrl(blob) : null; // an <img> runs nothing in it
    const bitmap = await createImageBitmap(blob);
    const scale = Math.min(1, Math.max(box.width / bitmap.width, box.height / bitmap.height) * Math.min(devicePixelRatio, 2));
    const canvas = new OffscreenCanvas(Math.max(1, bitmap.width * scale), Math.max(1, bitmap.height * scale));
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return dataUrl(await canvas.convertToBlob({ type: "image/webp", quality: 0.8 }));
  }

  const SHAPES = new Set(["svg", "g", "path", "circle", "rect", "ellipse", "line", "polygon", "polyline"]);
  const DRAWN = /^(viewBox|d|cx|cy|r|rx|ry|x|y|x1|y1|x2|y2|width|height|points|transform|fill|fill-rule|clip-rule|fill-opacity|stroke|stroke-width|stroke-linecap|stroke-linejoin|opacity|preserveAspectRatio)$/;
  function drawing(node) {
    const name = node.localName;
    if (!SHAPES.has(name)) return "";
    const look = getComputedStyle(node);
    if (look.display === "none") return "";
    const given = [...node.attributes].filter((attribute) => DRAWN.test(attribute.name) && !/url\(/i.test(attribute.value))
      .map((attribute) => ` ${attribute.name}="${escape(attribute.value)}"`).join("");
    const fill = name === "svg" || name === "g" || /url\(/.test(look.fill) ? "" : ` style="fill:${escape(look.fill)}"`;
    return `<${name}${given}${fill}>${[...node.children].map(drawing).join("")}</${name}>`;
  }

  const CLEAR = "rgba(0, 0, 0, 0)";
  async function take() {
    const parts = [];
    const layers = []; // of each part: the z-index of everything around it
    const pending = [];
    // What scrolls or is cut off on the page is cut off here.
    let edge = { left: 0, top: 0, right: innerWidth, bottom: innerHeight * 2 };
    const cut = (box) => {
      const sides = [edge.top - box.top, box.left + box.width - edge.right, box.top + box.height - edge.bottom, edge.left - box.left];
      return sides.some((side) => side > 0.5) ? `clip-path:inset(${sides.map((side) => px(Math.max(0, side))).join(" ")});` : "";
    };
    const place = (box) => `left:${px(box.left)};top:${px(box.top)};width:${px(box.width)};height:${px(box.height)};${cut(box)}`;
    let layer = [];
    const add = (part) => {
      layers.push(layer);
      return parts.push(part) - 1;
    };
    const put = (box, css, inside = "") => add(`<div style="${place(box)}${escape(css)}">${inside}</div>`);

    // Word by word, as the page broke it into lines.
    function linesOf(node) {
      const lines = [];
      const range = document.createRange();
      for (const { 0: word, index } of node.data.matchAll(/\S+/g)) {
        range.setStart(node, index);
        range.setEnd(node, index + word.length);
        const box = range.getBoundingClientRect();
        if (!box.width) continue;
        const line = lines.at(-1);
        if (line && Math.abs(line.top - box.top) < box.height / 2) {
          line.text += ` ${word}`;
          line.left = Math.min(line.left, box.left);
          line.right = Math.max(line.right, box.right);
        } else {
          lines.push({ text: word, left: box.left, right: box.right, top: box.top, height: box.height });
        }
      }
      return lines;
    }

    function texts(element, look) {
      const font = `font:${look.fontStyle} ${look.fontWeight} ${look.fontSize}/normal ${look.fontFamily};color:${look.color};direction:${look.direction};letter-spacing:${look.letterSpacing};white-space:pre;`;
      for (const node of element.childNodes) {
        if (node.nodeType !== Node.TEXT_NODE || !node.data.trim()) continue;
        let holder = element;
        while (getComputedStyle(holder).display.startsWith("inline") && holder.parentElement) holder = holder.parentElement;
        const clip = holder.getBoundingClientRect();
        if (clip.width < 2 || clip.height < 2) continue;
        const cuts = getComputedStyle(holder).overflow !== "visible";
        const lines = linesOf(node).filter(({ top, height }) => !cuts || top + height / 2 < clip.bottom);
        const all = linesOf(node).length;
        lines.forEach(({ text, left, right, top, height }, at) => {
          const box = { left, top, width: right - left + 1, height };
          if (!onScreen({ ...box, right, bottom: top + height })) return;
          const more = at === lines.length - 1 && lines.length < all;
          const long = cuts && (right > clip.right + 1 || left < clip.left - 1);
          if (more || long) {
            box.left = Math.max(left, clip.left);
            box.width = Math.min(right, clip.right) - box.left;
            if (more) text += "\u2026";
          }
          put(box, `${font}${long ? "overflow:hidden;text-overflow:ellipsis" : ""}`, escape(text));
        });
      }
    }

    // Such as the dot between an artist and an album.
    function mark(element, box) {
      const look = getComputedStyle(element, "::before");
      const text = look.content.match(/^"([^"\\]+)"$/)?.[1];
      if (!text?.trim() || look.display === "none" || look.position !== "static") return;
      const width = parseFloat(look.width) || 0;
      const left = look.direction === "rtl" ? box.right - width : box.left;
      put({ left, top: box.top, width: width + 1, height: box.height }, `font:${look.fontWeight} ${look.fontSize}/${look.lineHeight} ${look.fontFamily};color:${look.color};white-space:pre`, escape(text));
    }

    function hint(input, look) {
      const box = input.getBoundingClientRect();
      const inner = { left: box.left + parseFloat(look.paddingLeft), top: box.top, width: box.width - parseFloat(look.paddingLeft) - parseFloat(look.paddingRight), height: box.height };
      put(inner, `font:${look.fontWeight} ${look.fontSize}/${px(box.height)} ${look.fontFamily};color:${getComputedStyle(input, "::placeholder").color};direction:${look.direction};white-space:pre;overflow:hidden`, escape(input.placeholder));
    }

    function walk(element, turned = false) {
      if (element.localName === TAG || /^(script|style|template|video|iframe|noscript)$/.test(element.localName)) return;
      const look = getComputedStyle(element);
      if (look.display === "none" || Number(look.opacity) < 0.05) return;
      const box = element.getBoundingClientRect();
      const seen = onScreen(box);
      const outside = layer;
      if (look.zIndex !== "auto" && look.position !== "static") layer = [...layer, Number(look.zIndex)];
      else if (look.position === "fixed") layer = [...layer, 0];
      paint(element, look, box, seen, turned);
      layer = outside;
    }

    function paint(element, look, box, seen, turned) {
      const [a, , , d] = look.transform.match(/-?[\d.e-]+/g)?.map(Number) ?? [];
      if (a < -0.9 && d < -0.9) turned = !turned; // an arrow the other way round
      if (!seen && box.width > 0 && box.height > 0 && look.overflow !== "visible") return;
      if (seen && look.visibility === "visible") {
        const frame = `border-radius:${look.borderRadius};`;
        const border = look.borderStyle !== "none" && parseFloat(look.borderWidth) > 0 ? `border-style:${look.borderStyle};border-width:${look.borderWidth};border-color:${look.borderColor};` : "";
        const gradient = /^(linear|radial)-gradient\([^"<>]*\)$/.test(look.backgroundImage) ? `background-image:${look.backgroundImage};` : "";
        if (look.backgroundColor !== CLEAR || border || gradient) {
          put(box, `${frame}${border}${gradient}background-color:${look.backgroundColor};opacity:${look.opacity}`);
        }
        if (element.localName === "svg") {
          put(box, `color:${look.color};fill:${look.fill};${turned ? "rotate:180deg" : ""}`, drawing(element));
          return;
        }
        if (element.localName === "img" && element.naturalWidth) {
          let round = look.borderRadius;
          for (let parent = element.parentElement, up = 0; parent && up < 5 && parseFloat(round) === 0; parent = parent.parentElement, up++) {
            const outer = getComputedStyle(parent);
            if (outer.overflow !== "visible") round = outer.borderRadius;
          }
          const where = place(box);
          const at = add("");
          pending.push(shrink(element, box).then((source) => {
            if (source) parts[at] = `<img alt="" decoding="sync" src="${escape(source)}" style="${where}object-fit:${look.objectFit};border-radius:${escape(round)}">`;
            return source?.length ?? 0;
          }).catch(() => 0));
          return;
        }
        if (element.localName === "input" && element.placeholder && !element.value) hint(element, look);
        mark(element, box);
        texts(element, look);
      }
      const before = edge;
      if (look.overflowX !== "visible" && element !== document.body && element !== document.documentElement && box.width > 0) {
        edge = { left: Math.max(edge.left, box.left), top: Math.max(edge.top, box.top), right: Math.min(edge.right, box.right), bottom: Math.min(edge.bottom, box.bottom) };
      }
      for (const child of (element.shadowRoot ?? element).children) walk(child, turned);
      edge = before;
    }
    walk(document.body);
    const [empty, chips] = [missing(), hasChips()];
    const order = parts.map((_, at) => at).sort((one, other) => {
      const [first, second] = [layers[one], layers[other]];
      for (let depth = 0; depth < Math.max(first.length, second.length); depth++) {
        const difference = (first[depth] ?? 0) - (second[depth] ?? 0);
        if (difference) return difference;
      }
      return one - other;
    });
    const sizes = await Promise.all(pending);
    if (sizes.reduce((sum, size) => sum + size, 0) > MAX_IMAGES) return null;

    // Where a click goes while it is only a picture.
    const links = [...document.querySelectorAll("a[href]")].filter((link) => link.origin === location.origin).flatMap((link) => {
      const box = link.getBoundingClientRect();
      return onScreen(box) ? [[box.left, box.top, box.right, box.bottom].map(Math.round).concat(link.pathname + link.search)] : [];
    });
    const back = [document.querySelector("ytd-app, ytmusic-app"), document.body, document.documentElement]
      .map((element) => element && getComputedStyle(element).backgroundColor).find((color) => color && color !== CLEAR);
    return { width: innerWidth, height: innerHeight, links, empty, chips, back: back ?? (document.documentElement.hasAttribute("dark") ? "#0f0f0f" : "#fff"), body: order.map((at) => parts[at]).join("") };
  }

  // The fonts on the page, inside the picture: loading them takes too long.
  let fonts;
  async function readFonts() {
    const ranges = (text) => [...text.matchAll(/[\da-f]+(?:-[\da-f]+)?/gi)].map(([range]) => range.split("-").map((end) => parseInt(end, 16)).join("-")).join();
    const nameOf = (family, style, range) => [family.replace(/["']/g, "").trim(), style || "normal", ranges(range)].join("|");
    // Also those of the last picture, which hold all weights in one.
    const loaded = [...document.fonts].filter(({ status }) => status === "loaded").map((face) => {
      const [from, to = from] = face.weight.split(" ").map((weight) => ({ normal: 400, bold: 700 })[weight] ?? Number(weight));
      return { name: nameOf(face.family, face.style, face.unicodeRange), from, to };
    });
    const isUsed = (name, weight) => loaded.some((face) => face.name === name && parseInt(weight) >= face.from && parseInt(weight) <= face.to);
    const files = new Map(); // one file holds several weights
    for (const { href } of document.querySelectorAll('link[rel=stylesheet][href*="fonts.googleapis.com/css"]')) {
      const sheet = await (await fetch(href, { credentials: "omit", cache: "force-cache" })).text();
      for (const [face] of sheet.matchAll(/@font-face\s*\{[^}<]*\}/g)) {
        const value = (name) => face.match(new RegExp(`${name}:\\s*([^;}]+)`))?.[1].trim() ?? "";
        const url = face.match(/url\((https:\/\/fonts\.gstatic\.com\/[^)"']+\.woff2)\)/)?.[1];
        if (!url || !isUsed(nameOf(value("font-family"), value("font-style"), value("unicode-range")), value("font-weight"))) continue;
        const file = files.get(url) ?? { family: value("font-family"), style: value("font-style") || "normal", range: value("unicode-range"), weights: [] };
        file.weights.push(...value("font-weight").split(" ").map(Number));
        files.set(url, file);
      }
    }
    let css = "";
    let size = 0;
    for (const [url, { family, style, range, weights }] of files) {
      const blob = await (await fetch(url, { credentials: "omit", cache: "force-cache" })).blob();
      if ((size += blob.size) > 4e5) break;
      const source = await dataUrl(new Blob([blob], { type: "font/woff2" }));
      css += `@font-face { font-family: ${family}; font-style: ${style}; font-weight: ${Math.min(...weights)} ${Math.max(...weights)}; font-display: block; src: url(${source}) format("woff2"); unicode-range: ${range} }\n`;
    }
    return css;
  }

  // ── Keeping it ───────────────────────────────────────────
  const strip = (html) => {
    const from = html.indexOf(START);
    const to = html.indexOf(END);
    return from < 0 || to < 0 ? html : html.slice(0, from) + html.slice(to + END.length);
  };

  async function find() {
    for (const name of await caches.keys()) {
      const cache = await caches.open(name);
      const response = await cache.match(SHELL);
      if (response) return { cache, response };
    }
    return null;
  }

  const save = async (cache, response, html) => cache.put(SHELL, new Response(html, { status: response.status, statusText: response.statusText, headers: response.headers }));

  const isKept = async () => Boolean((await (await find())?.response.text())?.includes(START));

  // `suits`: whether YouTube's copy is for the account on the page. `session`
  // marks the sign-in it was taken in, `feed` the feed it shows.
  let lacked;
  async function keep(suits, session, feed) {
    if (location.pathname !== "/" || document.hidden || !isTop() || !isThere() || document.querySelector(TAG)) return false;
    // Not while icons are missing, unless they are still missing the next time.
    const lacks = missing();
    if (lacks && lacks !== lacked) {
      lacked = lacks;
      return false;
    }
    await document.fonts.ready;
    const picture = await take();
    if (!picture || location.pathname !== "/" || !isTop()) return false;
    fonts ||= await readFonts().catch(() => "");
    const found = await find();
    if (!found) return false;
    const old = await found.response.text();
    if (!suits(old)) return false;

    const others = [...(old.match(new RegExp(`${START}[\\s\\S]*${END}`))?.[0] ?? "").matchAll(/<!--size (\d+)-->[\s\S]*?<!--\/size-->/g)]
      .filter(([, width]) => Number(width) !== picture.width).map(([all]) => all).slice(0, SIZES - 1);
    const name = `w${picture.width}`;
    // On a scaled screen the real width is a fraction, which innerWidth rounds.
    const fresh = `<!--size ${picture.width}--><style>@media (min-width: ${picture.width - 1}px) and (max-width: ${picture.width + 1}px) and (max-height: ${picture.height + 60}px) { ${TAG}.${name} { display: block } }</style>`
      + `<${TAG} class="${name}" data-session="${escape(session)}" data-feed="${escape(feed)}" data-links="${escape(JSON.stringify(picture.links))}" data-empty="${picture.empty}" data-chips="${picture.chips}" aria-hidden="true" style="background:${escape(picture.back)}">${picture.body}</${TAG}><!--/size-->`;
    // Gone by itself after a while, should nothing take it away.
    const style = `<style>${fonts}
${TAG} { display: none; position: fixed; inset: 0; z-index: 2147483647; overflow: hidden; contain: strict; animation: ${TAG}-end 0s 12s forwards }
${TAG} * { box-sizing: border-box; margin: 0 }
${TAG} > * { position: absolute }
${TAG} svg { display: block; width: 100%; height: 100% }
@keyframes ${TAG}-end { to { visibility: hidden } }
</style>`;
    // The page's own <head> follows in the body, where its parts work as well:
    // the browser shows nothing before there is a body.
    const plain = strip(old);
    const at = plain.match(/<html[^>]*>/i);
    if (!at) return false;
    const start = at.index + at[0].length;
    await save(found.cache, found.response, `${plain.slice(0, start)}${START}<body>${style}${fresh}${others.join("")}${END}${plain.slice(start)}`);
    return true;
  }

  // ── Taking it away ───────────────────────────────────────
  // They come with the first bytes, if at all, but not all at once: something
  // else of the page behind them means that no more will follow.
  const arrived = (async () => {
    while (document.readyState === "loading" && !document.querySelector(`${TAG} ~ :not(${TAG}, style)`)) await sleep(10);
  })();
  (async () => {
    await arrived;
    const all = [...document.querySelectorAll(TAG)];
    const end = () => { for (const picture of all) picture.remove(); };
    const shown = all.find((picture) => getComputedStyle(picture).display !== "none");
    if (!shown || location.pathname !== "/") return end();
    // A link opens at once; anything else is clicked once the page can take it.
    let click;
    const links = JSON.parse(shown.dataset.links ?? "[]");
    const open = ({ clientX: x, clientY: y, button, ctrlKey, metaKey, shiftKey }) => {
      const to = links.findLast(([left, top, right, bottom]) => x >= left && x <= right && y >= top && y <= bottom)?.[4];
      if (to && (button === 1 || ctrlKey || metaKey || shiftKey)) window.open(to);
      else if (to && button === 0) location.assign(to);
      else if (button === 0) click = [x, y];
    };
    shown.addEventListener("click", open);
    shown.addEventListener("auxclick", open);
    // And what is scrolled is scrolled then.
    let scrolled = 0;
    shown.addEventListener("wheel", (event) => {
      if (event.ctrlKey) return;
      event.preventDefault();
      scrolled += event.deltaY * (event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 40 : 1);
    }, { passive: false });
    // Signed out or in again since: not for a moment longer.
    const signedIn = /(?:^|; )(?:__Secure-3PAPISID|SAPISID)=/.test(document.cookie);
    if (signedIn !== Boolean(shown.dataset.session)) return end();
    // Twice in a row, as the page is still being built. Not for ever: a picture
    // cannot be used.
    const isComplete = () => isThere() && missing() <= Number(shown.dataset.empty ?? 0) && (hasChips() || shown.dataset.chips !== "true");
    const until = performance.now() + 10000;
    const isShown = () => getComputedStyle(shown).display !== "none"; // the window has another size now
    for (let calm = 0; calm < 2 && performance.now() < until && isShown() && isTop() && location.pathname === "/";) {
      await sleep(50);
      calm = isComplete() ? calm + 1 : 0;
    }
    if (location.pathname === "/" && !click && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      await shown.animate({ opacity: [1, 0] }, { duration: 180, easing: "ease-out", fill: "forwards" }).finished.catch(() => {});
    }
    end();
    if (scrolled > 0) scrollBy({ top: scrolled, behavior: "smooth" });
    if (click) document.elementFromPoint(...click)?.closest("a, button")?.click();
  })();

  const end = (unless) => { for (const picture of document.querySelectorAll(TAG)) if (picture.dataset.session !== unless) picture.remove(); };
  // Of the picture on the screen. Undefined: there is none.
  const feed = () => [...document.querySelectorAll(TAG)].find((picture) => getComputedStyle(picture).display !== "none")?.dataset.feed;
  return { keep, isKept, arrived, end, feed };
})();
