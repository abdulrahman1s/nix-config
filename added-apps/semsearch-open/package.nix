{ lib, writeTextFile, python3, xdg-utils, glib, dbus
  # The editor that opens source code at a line; {file} and {line} are filled in.
, editorCommand ? [ "zeditor" "{file}:{line}" ]
}:

# Opens a semantic-search result at its page, moment or line. The Vicinae
# extension calls it by store path; it is also on PATH for use from a terminal.
writeTextFile {
  name = "semsearch-open";
  executable = true;
  destination = "/bin/semsearch-open";
  text = builtins.replaceStrings
    [ "@python3@" "@xdgUtils@" "@glib@" "@dbus@" "@editorCommand@" ]
    [ "${python3}" "${xdg-utils}" "${glib.bin}" "${dbus}" (builtins.toJSON editorCommand) ]
    (builtins.readFile ./semsearch-open.py);
  meta = {
    description = "Open a file at a page, timestamp or line with the installed viewers";
    license = lib.licenses.mit;
    mainProgram = "semsearch-open";
    platforms = lib.platforms.linux;
  };
}
