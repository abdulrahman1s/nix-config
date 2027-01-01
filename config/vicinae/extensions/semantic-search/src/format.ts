import { homedir } from "node:os";
import { Icon } from "@vicinae/api";
import type { Hit, Kind } from "./daemon";

const home = homedir();

export const tilde = (path: string) => (path === home || path.startsWith(home + "/") ? "~" + path.slice(home.length) : path);

export function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  const rest = String(whole % 60).padStart(2, "0");
  return hours > 0 ? `${hours}:${String(minutes).padStart(2, "0")}:${rest}` : `${minutes}:${rest}`;
}

export function size(bytes: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${unit === 0 ? value : value.toFixed(1)} ${units[unit]}`;
}

export const count = (value: number) => value.toLocaleString("en-US");

export const kindIcon: Record<Kind, Icon> = {
  document: Icon.Text,
  pdf: Icon.BlankDocument,
  image: Icon.Image,
  audio: Icon.Music,
  video: Icon.FilmStrip,
  code: Icon.Code,
};

export const kindTitle: Record<Kind, string> = {
  document: "Document",
  pdf: "PDF",
  image: "Picture",
  audio: "Audio",
  video: "Video",
  code: "Code",
};

/** Where in the file a hit points, in a few characters ("p. 3", "1:25", "line 42"), or undefined. */
export function place(hit: Hit): string | undefined {
  if (hit.line != null) return `line ${hit.line}`;
  if (hit.loc == null) return undefined;
  switch (hit.segment) {
    case "page":
    case "page_image":
      return `p. ${hit.loc}`;
    case "slide":
      return `slide ${hit.loc}`;
    case "sheet":
      return `sheet ${hit.loc}`;
    case "audio":
    case "frame":
      return clock(hit.loc);
    case "lines":
      return `line ${hit.loc}`;
    default:
      return undefined;
  }
}

/** The title of the primary action: what opening this hit will do. */
export function openTitle(hit: Hit): string {
  if (hit.line != null || hit.segment === "lines") return `Open at Line ${hit.line ?? hit.loc}`;
  if (hit.loc != null && (hit.segment === "page" || hit.segment === "page_image")) return `Open at Page ${hit.loc}`;
  if (hit.loc != null && (hit.segment === "audio" || hit.segment === "frame")) return `Play from ${clock(hit.loc)}`;
  return "Open";
}

/** Arguments for the opener that the system configuration provides (semsearch-open). */
export function openArguments(hit: Hit): string[] {
  if (hit.kind === "code") return ["--line", String(hit.line ?? hit.loc ?? 1), hit.path];
  if (hit.loc != null && (hit.segment === "page" || hit.segment === "page_image")) {
    return ["--page", String(hit.loc), hit.path];
  }
  if (hit.loc != null && (hit.segment === "audio" || hit.segment === "frame")) {
    return ["--time", String(Math.floor(hit.loc)), hit.path];
  }
  return [hit.path];
}

export function matchedBy(hit: Hit): string {
  if (hit.semantic && hit.keyword > 0) return "meaning and words";
  if (hit.semantic) return "meaning";
  return hit.keyword > 0 ? "exact words" : "meaning (weak)";
}

const escapeMarkdown = (text: string) => text.replace(/([\\`*_{}[\]<>#|~])/g, "\\$1");

/** `text` as markdown with the query's words in bold. */
export function highlight(text: string, terms: string[]): string {
  const words = terms.filter((term) => term.length >= 2).map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (words.length === 0) return escapeMarkdown(text);
  const pattern = new RegExp(`(${words.join("|")})`, "giu");
  return text
    .split(pattern)
    .map((piece, index) => (index % 2 === 1 ? `**${escapeMarkdown(piece)}**` : escapeMarkdown(piece)))
    .join("");
}

const languages: Record<string, string> = {
  py: "python", rs: "rust", ts: "typescript", tsx: "tsx", js: "javascript", jsx: "jsx", go: "go", c: "c",
  h: "c", cpp: "cpp", hpp: "cpp", java: "java", kt: "kotlin", rb: "ruby", sh: "bash", zsh: "bash", nix: "nix",
  lua: "lua", swift: "swift", cs: "csharp", php: "php", sql: "sql", toml: "toml", yaml: "yaml", yml: "yaml",
  md: "markdown", css: "css", kdl: "kdl",
};

export function language(path: string): string {
  const extension = path.includes(".") ? path.slice(path.lastIndexOf(".") + 1).toLowerCase() : "";
  return languages[extension] ?? "";
}
