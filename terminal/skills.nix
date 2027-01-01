{ lib, pkgs, username, ... }:

let
  inherit (pkgs.addedApps) rea-agents chrome-devtools-mcp modern-web-guidance;
  repositories = {
    vercel-skills = pkgs.fetchFromGitHub {
      owner = "vercel-labs";
      repo = "skills";
      rev = "7407f3893ad4dceab546ac002c3ef806e4000c73";
      hash = "sha256-/B2el3+KYXohGCM4JaHl2EUx1c6mlYdUNrWiE0z/7lA=";
    };
    mattpocock = pkgs.fetchFromGitHub {
      owner = "mattpocock";
      repo = "skills";
      rev = "c55ee46073ed923f86ce59a5eb3b6d895095d1b7";
      hash = "sha256-L3CpIT2DeI+fUFl9fcygojtQo2DzEen69rMD1XqR1vM=";
    };
    resumeskills = pkgs.fetchFromGitHub {
      owner = "paramchoudhary";
      repo = "resumeskills";
      rev = "74ae19e7c62b0516d1c298328e5544976c12da5d";
      hash = "sha256-Mv1rSfP5TzeQiyt5+KLSJqPWBr7w6dEgqt4PuGE3hAc=";
    };
    cloudflare = pkgs.fetchFromGitHub {
      owner = "cloudflare";
      repo = "skills";
      rev = "6dc7604903127485e7e4cb26314651ebd4a4df19";
      hash = "sha256-5Qf3xeVzMrR0vE2oQZQypO63mE8Nz41GzxZT1fPDecA=";
    };
    anthropics = pkgs.fetchFromGitHub {
      owner = "anthropics";
      repo = "skills";
      rev = "34040c9c568585f6929bedeaad110ad08f079624";
      hash = "sha256-tI4bTTBfI1ylltklGyiyA7pLoKXEWtrT6lrmwrpLbCw=";
    };
    vercel-agent-skills = pkgs.fetchFromGitHub {
      owner = "vercel-labs";
      repo = "agent-skills";
      rev = "063bee94c3f4df8453406c830b0a7df0f2860278";
      hash = "sha256-tTSJf53OQltUfxTH4hdqcnw5ywCjCZP8/JqQ593cyB8=";
    };
    # The user's own, with releases: https://github.com/abdulrahman1s/gh-repo-skill
    gh-repo-skill = pkgs.fetchFromGitHub {
      owner = "abdulrahman1s";
      repo = "gh-repo-skill";
      rev = "d0f3ed639345102d79cb55170e6ea11a8a401169"; # after v0.1.1
      hash = "sha256-bh4HGGRkfZMvOdVSMOx5jF43R0/r2QE8uBHR+IS812A=";
    };
  };

  skills = {
    find-skills = "${repositories.vercel-skills}/skills/find-skills";
    codebase-design = "${repositories.mattpocock}/skills/engineering/codebase-design";
    resume-bullet-writer = "${repositories.resumeskills}/skills/resume-bullet-writer";
    wrangler = "${repositories.cloudflare}/skills/wrangler";
    frontend-design = "${repositories.anthropics}/skills/frontend-design";
    vercel-react-best-practices = "${repositories.vercel-agent-skills}/skills/react-best-practices";
    web-design-guidelines = "${repositories.vercel-agent-skills}/skills/web-design-guidelines";
    gh-repo = "${repositories.gh-repo-skill}/skills/gh-repo";
    chrome-devtools = "${chrome-devtools-mcp}/lib/node_modules/chrome-devtools-mcp/skills/chrome-devtools";
    reverse-engineer-anything = "${rea-agents}/lib/rea-agents/skills/reverse-engineer-anything";
    modern-web-guidance = "${modern-web-guidance}/lib/node_modules/modern-web-guidance/skills/modern-web-guidance";
    computer-use = ../.agents/skills/computer-use;
    router-info = ../.agents/skills/router-info;
  };

  agentFiles = builtins.listToAttrs (lib.concatMap
    (name: map
      (agent: {
        name = "${agent}/skills/${name}";
        value = {
          source = skills.${name};
          # Replace the existing manual install, whose SKILL.md matches this revision.
          clobber = name == "find-skills" && agent == ".agents";
        };
      })
      [ ".agents" ".claude" ])
    (builtins.attrNames skills));
  rtkSkill = "/home/${username}/system-conf/.agents/skills/rtk/SKILL.md";

  # Headers for the router-info MCP server (Router Info on the home router).
  # Claude Code runs it per connection (`headersHelper`), so the agent token
  # stays in the agenix secret instead of ~/.claude.json.
  routerInfoToken = ../secrets/router-info-agent-token.age;
  routerInfoTokenPath = "/run/agenix/router-info-agent-token";
  routerInfoHeaders = pkgs.writeShellScript "router-info-mcp-headers" ''
    token=$(${pkgs.coreutils}/bin/cat ${routerInfoTokenPath} 2>/dev/null) || {
      echo "router-info: no agent token in ${routerInfoTokenPath}; see the router-info skill" >&2
      exit 1
    }
    printf '{"Authorization":"Bearer %s"}\n' "$token"
  '';
in
{
  # A Router Info agent token (dashboard → Ask anything → settings → AI agents),
  # once `just secret add router-info-agent-token` has stored one.
  age.secrets = lib.optionalAttrs (builtins.pathExists routerInfoToken) {
    router-info-agent-token = {
      file = routerInfoToken;
      owner = username;
      mode = "0400";
    };
  };

  hjem.users.${username}.files = agentFiles // {
    ".codex/skills/reverse-engineer-anything".source = skills.reverse-engineer-anything;
    ".codex/skills/computer-use".source = skills.computer-use;
    ".codex/skills/router-info".source = skills.router-info;
    ".local/bin/router-info-mcp-headers".source = routerInfoHeaders;
    ".agents/skills/rtk/SKILL.md".source = rtkSkill;
    ".claude/skills/rtk/SKILL.md".source = rtkSkill;
  };
}
