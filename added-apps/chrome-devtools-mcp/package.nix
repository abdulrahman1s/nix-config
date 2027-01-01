{ lib, stdenvNoCC, src, version, makeWrapper, nodejs }:

# The npm tarball bundles every dependency, so pin it instead of letting `npx`
# pull an unpinned package for a server that controls the logged-in browser.
stdenvNoCC.mkDerivation {
  pname = "chrome-devtools-mcp";
  inherit src version;

  nativeBuildInputs = [ makeWrapper ];

  dontConfigure = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall

    root="$out/lib/node_modules/chrome-devtools-mcp"
    mkdir -p "$root"
    cp -r . "$root/"

    # Attach to the running Brave Agent (added-apps/brave-agent) through its
    # profile's DevToolsActivePort. The user's own Brave runs as another system
    # user and refuses remote debugging. Usage statistics and trace URLs
    # otherwise go to Google.
    makeWrapper ${lib.getExe nodejs} "$out/bin/chrome-devtools-mcp" \
      --add-flags "$root/out/Default/gen/src/bin/chrome-devtools-mcp.js" \
      --add-flags '--autoConnect --userDataDir "$HOME/.config/BraveSoftware/Brave-Agent"' \
      --add-flags '--no-usage-statistics --no-performance-crux --experimentalVision=true' \
      --set CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS 1

    substituteInPlace "$root/skills/chrome-devtools/SKILL.md" \
      --replace-fail \
        '**Browser lifecycle**: Browser starts automatically on first tool call using a persistent Chrome profile. Configure via CLI args in the MCP server configuration: `npx chrome-devtools-mcp@latest --help`.' \
        '**Browser lifecycle**: The server attaches to a running Brave Agent, a browser of its own for agents; it does not start one. If it cannot connect, run `brave-agent` in the background and try again. It has none of the user'"'"'s logins: when a site needs one, ask the user to sign in there. The user'"'"'s own Brave cannot be controlled, on purpose. Open your own tab with `new_page` and `background: true` and close it when done. The server is managed by Nix (`added-apps/chrome-devtools-mcp`).'

    runHook postInstall
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    HOME="$TMPDIR" "$out/bin/chrome-devtools-mcp" --version | grep -F '${version}'
    runHook postInstallCheck
  '';

  meta = {
    description = "MCP server that lets agents control and debug the running browser";
    homepage = "https://github.com/ChromeDevTools/chrome-devtools-mcp";
    license = lib.licenses.bsd3;
    mainProgram = "chrome-devtools-mcp";
    platforms = lib.platforms.linux;
  };
}
