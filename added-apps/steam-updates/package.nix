{ lib, python3Packages, libnotify }:

# Terminal UI and CLI for choosing which Steam games may update. A denied game's
# appmanifest names the newest build Steam knows, so Steam shows it as up to
# date and launches the installed files (see steam_updates/updates.py).
python3Packages.buildPythonApplication {
  pname = "steam-updates";
  version = "0.1.0";
  pyproject = true;

  src = ./src;

  build-system = [ python3Packages.setuptools ];
  dependencies = [ python3Packages.textual ];

  # notify-send for the watcher's warnings; steam, niri, and systemd-run come
  # from the user's PATH, since they control the desktop's own Steam.
  makeWrapperArgs = [ "--suffix" "PATH" ":" (lib.makeBinPath [ libnotify ]) ];

  nativeCheckInputs = [ python3Packages.unittestCheckHook ];
  unittestFlags = [ "-s" "tests" "-t" "." ];

  meta = {
    description = "Allow or deny updates per Steam game; denied games look up to date";
    license = lib.licenses.mit;
    mainProgram = "steam-updates";
    platforms = lib.platforms.linux;
  };
}
