# Who can decrypt what. To encrypt all of them again after a change here, as root on the
# PC: `agenix --rekey -i /persist/root/.ssh/agenix_ed25519`.
let
  # A key of its own that only root can read (system/networking.nix). Not the user's SSH
  # key, which every program of the user can read.
  pc = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHHOjO2VPRYRkfbjo24AjCastlmwMj4mA797ZreEduIE";
  # The MacBook's SSH host key, which only root can read there (hosts/macbook).
  macbook = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIM/OXC1hwqTc5SCV0S0PsqoC+HizMVsr++ZQvkxKWBnX";
in
{
  "nextdns-upstream.age".publicKeys = [ pc macbook ];
  "router-info-agent-token.age".publicKeys = [ pc macbook ];
  "clef-token.age".publicKeys = [ pc macbook ];
  "stremio-addons.age".publicKeys = [ pc macbook ];
  "rclone.conf.age".publicKeys = [ pc macbook ];
  "personal-ai-cloud-env.age".publicKeys = [ pc macbook ];
  "nix-cache-netrc.age".publicKeys = [ pc macbook ];

  # Only for the PC: a second computer on the same tunnel would receive part of its
  # visitors, and the Mac keeps its own passwords.
  "cloudflare-tunnel-token.age".publicKeys = [ pc ];
  "user-password-hash.age".publicKeys = [ pc ];
  "root-password-hash.age".publicKeys = [ pc ];
}
