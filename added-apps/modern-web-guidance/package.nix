{ lib, stdenvNoCC, src, version, makeWrapper, nodejs }:

# Chrome's Modern Web Guidance agent skill plus the CLI it drives. Upstream's
# SKILL.md runs `npx -y modern-web-guidance@latest`, which would pull an
# unpinned package from npm on every search. The npm tarball already bundles
# the CLI, its guide index and the matching SKILL.md, so pin it here and point
# the skill at the local binary instead.
stdenvNoCC.mkDerivation {
  pname = "modern-web-guidance";
  inherit src version;

  nativeBuildInputs = [ makeWrapper ];

  dontConfigure = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall

    root="$out/lib/node_modules/modern-web-guidance"
    skill="$root/skills/modern-web-guidance"
    mkdir -p "$root"
    # The CLI reads its version from ../../package.json and its index from
    # gen/ beside modern-web.mjs, so keep the package layout intact.
    cp -r package.json LICENSE skills "$root/"

    # Google logs each search query and retrieved guide unless this is set.
    makeWrapper ${lib.getExe nodejs} "$out/bin/modern-web-guidance" \
      --add-flags "$skill/modern-web.mjs" \
      --set DISABLE_TELEMETRY 1

    substituteInPlace "$skill/SKILL.md" \
      --replace-fail 'npx -y modern-web-guidance@latest' "$out/bin/modern-web-guidance" \
      --replace-fail 'Run `modern-web-guidance` directly with `npx` using' 'Run `modern-web-guidance` using'

    # Replace the npx/pnpx runner advice, which no longer applies.
    awk -v cli="$out/bin/modern-web-guidance" '
      /^## Using npx \/ pnpx$/ {
        print "## Running the CLI"
        print ""
        print "- The CLI is installed locally at `" cli "` with its guide index bundled and needs no network access; call it by that path."
        print ""
        skipping = 1
        replaced = 1
        next
      }
      skipping && /^## / { skipping = 0 }
      !skipping { print }
      END { if (!replaced) exit 1 }
    ' "$skill/SKILL.md" > SKILL.md.new
    mv SKILL.md.new "$skill/SKILL.md"

    if grep -nE 'npx|pnpx' "$skill/SKILL.md"; then
      echo "SKILL.md still refers to npx; update the rewrite above" >&2
      exit 1
    fi

    runHook postInstall
  '';

  meta = {
    description = "Agent skill and CLI with modern web platform best practices from Chrome";
    homepage = "https://developer.chrome.com/docs/modern-web-guidance";
    license = lib.licenses.asl20;
    mainProgram = "modern-web-guidance";
    platforms = lib.platforms.all;
  };
}
