import { spawn } from "node:child_process";
import { closeMainWindow, showToast, Toast } from "@vicinae/api";
import type { Hit } from "./daemon";
import { openArguments } from "./format";

// The system configuration replaces this with the store path of semsearch-open,
// which knows the installed viewers. Unreplaced (a development build), the
// program is looked up on PATH.
const packaged = "@semsearchOpen@";
const opener = packaged.startsWith("@") ? "semsearch-open" : packaged;

function run(args: string[]): Promise<void> {
  return new Promise((resolve, reject) => {
    const child = spawn(opener, args, { detached: true, stdio: "ignore" });
    child.once("error", reject);
    child.once("spawn", () => {
      child.unref();
      resolve();
    });
  });
}

async function launch(args: string[]): Promise<void> {
  try {
    await run(args);
    await closeMainWindow();
  } catch (error) {
    await showToast({
      style: Toast.Style.Failure,
      title: "Could not open the file",
      message: error instanceof Error ? error.message : String(error),
    });
  }
}

/** Opens a hit where it matched: at its page, moment or line when the viewer for it can do that. */
export const openHit = (hit: Hit) => launch(openArguments(hit));

/** Shows a file in the file manager, selected. */
export const reveal = (path: string) => launch(["--reveal", path]);
