#!/usr/bin/env bash
# Copies logins from the PC to the MacBook. Run it on the PC:
#
#   hosts/macbook/copy-logins.sh          both parts
#   hosts/macbook/copy-logins.sh ai       Claude Code and Codex
#   hosts/macbook/copy-logins.sh brave    Brave: history, bookmarks, cookies, passwords, autofill, site data
#
# The Brave part asks for sudo on both computers: only root can read a profile. On its way the
# data is encrypted to the Mac's SSH host key, which only root there can read.
# What the Mac had before is kept beside the profile, in Brave-Origin-Nightly.before-<date>.
set -euo pipefail

mac=${MAC:-192.168.1.12}
options=(-o IdentitiesOnly=yes -i "$HOME/.ssh/id_ed25519" -o HostKeyAlias=macbook-nixos)
on_mac() { ssh "${options[@]}" "$USER@$mac" "$@"; }

copy_ai() {
  local file files=()
  for file in .claude/.credentials.json .codex/auth.json .codex/usagebar/{business,personal}/auth.json; do
    [ ! -f "$HOME/$file" ] || files+=("$file")
  done
  tar -C "$HOME" -ch "${files[@]}" | on_mac 'umask 077; tar -C "$HOME" -x --backup=numbered'

  # Of ~/.claude.json only the account: the rest is about this computer's projects.
  python3 -c '
import json, os
settings = json.load(open(os.path.expanduser("~/.claude.json")))
keys = ("oauthAccount", "hasCompletedOnboarding", "lastOnboardingVersion")
print(json.dumps({key: settings[key] for key in keys if key in settings}))' |
    on_mac 'python3 -c "
import json, os, sys
path = os.path.expanduser(\"~/.claude.json\")
settings = json.load(open(path)) if os.path.exists(path) else {}
settings.update(json.load(sys.stdin))
with open(os.open(path + \".new\", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), \"w\") as file:
    json.dump(settings, file, indent=2)
os.replace(path + \".new\", path)"'
  echo "Copied the logins of Claude Code and Codex."
}

# Runs as root on the PC and writes an archive to standard output.
export_brave=$(cat <<'ROOT'
set -euo pipefail
shopt -s nullglob
state=/var/lib/sandboxed
source=$state/brave/.config/BraveSoftware/Brave-Origin-Nightly
copy=$(mktemp -d "$state/.copy.XXXXXX")
frozen=()
thaw() { for group in "${frozen[@]}"; do echo 0 > "$group/cgroup.freeze" || true; done; frozen=(); }
trap 'thaw; rm -rf "$copy"' EXIT

# Brave stands still for the moment of the copy, so that the files fit together.
for group in /sys/fs/cgroup/sandboxed.slice/sandboxed-brave@*.service; do
  [ "$(< "$group/cgroup.freeze")" = 0 ] || continue
  frozen+=("$group")
  echo 1 > "$group/cgroup.freeze"
  for _ in {1..100}; do ! grep -q '^frozen 1' "$group/cgroup.events" || break; sleep 0.02; done
done
cp "$source/Local State" "$source/Last Version" "$copy/"
for profile in "$source/Default" "$source/Profile "*; do
  [ -d "$profile" ] || continue
  into=$copy/${profile##*/}
  mkdir "$into"
  for name in History Favicons "Top Sites" Shortcuts "Visited Links" Bookmarks Cookies \
    "Login Data" "Login Data For Account" "Web Data" "Account Web Data" "Local Storage" IndexedDB; do
    for file in "$profile/$name" "$profile/$name"-{journal,wal}; do
      [ ! -e "$file" ] || cp -a --reflink=auto "$file" "$into/"
    done
  done
done
thaw
echo "Sending $(du -sh "$copy" | cut -f1) of browser data ..." >&2
tar -C "$copy" -c --numeric-owner .
ROOT
)

# Runs as root on the Mac: FOLDER USER AGE PYTHON
import_brave=$(cat <<'ROOT'
set -euo pipefail
shopt -s nullglob
folder=$1 user=$2 age=$3 python=$4
state=/var/lib/sandboxed
target=$state/brave/.config/BraveSoftware/Brave-Origin-Nightly
[ -d "$target/Default" ] || { echo "Start Brave once on the Mac first." >&2; exit 1; }
owner=$(stat -c %u:%g "$target")
new=$(mktemp -d "$state/.copy.XXXXXX")
as_user() {
  setpriv --reuid "$user" --regid "$(id -g "$user")" --init-groups env HOME="/home/$user" \
    XDG_RUNTIME_DIR="/run/user/$(id -u "$user")" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u "$user")/bus" "$@"
}
trap 'rm -rf "$new"' EXIT

decrypt() { "$age" --decrypt -i /etc/ssh/ssh_host_ed25519_key "$1"; }
decrypt "$folder/profile.age" | tar -C "$new" -x --no-same-owner
newest=$(printf '%s\n' "$(< "$new/Last Version")" "$(< "$target/Last Version")" | sort -V | tail -n 1)
[ "$newest" = "$(< "$target/Last Version")" ] ||
  { echo "Brave is older on the Mac than on the PC. Update it there first." >&2; exit 1; }

# The key that cookies and passwords are encrypted with. First, because Brave deletes cookies
# that it cannot read.
decrypt "$folder/key.age" | as_user "$python" -c '
import secretstorage, sys
new = sys.stdin.buffer.read()
bus = secretstorage.dbus_init()
label = {"application": "brave", "xdg:schema": "chrome_libsecret_os_crypt_password_v2"}
items = list(secretstorage.search_items(bus, label))
if not new or not items:
    sys.exit("No key of Brave in the keyring. Start Brave once on the Mac, and log in to its desktop.")
for item in items:
    item.unlock()
    old = item.get_secret()
    if old != new:
        secretstorage.get_default_collection(bus).create_item(
            "Brave Safe Storage, before the copy", {"application": "brave-before-copy"}, old, replace=True)
        item.set_secret(new, item.get_secret_content_type())
'

systemctl stop sandboxed-brave.socket
trap 'rm -rf "$new"; systemctl start sandboxed-brave.socket' EXIT
for group in /sys/fs/cgroup/sandboxed.slice/sandboxed-brave@*.service; do
  echo 0 > "$group/cgroup.freeze"
done
systemctl stop 'sandboxed-brave@*.service'

before=$target.before-$(date +%Y%m%d-%H%M%S)
mkdir -m 0700 "$before"
cp -a "$target/Local State" "$before/"
for profile in "$new"/*/; do
  name=$(basename "$profile")
  mkdir -p "$target/$name" "$before/$name"
  for file in "$profile"*; do
    for old in "$target/$name/$(basename "$file")"{,-journal,-wal}; do
      [ ! -e "$old" ] || mv "$old" "$before/$name/"
    done
  done
  mv "$profile"* "$target/$name/"
  chown -hR "$owner" "$target/$name"
done
# Profiles that only the PC had.
"$python" - "$new/Local State" "$target/Local State" <<'PYTHON'
import json, sys
source, target = (json.load(open(path)) for path in sys.argv[1:])
known = target.setdefault("profile", {}).setdefault("info_cache", {})
for name, about in source.get("profile", {}).get("info_cache", {}).items():
    if name not in known:
        known[name] = about
        target["profile"].setdefault("profiles_order", []).append(name)
json.dump(target, open(sys.argv[2], "w"))
PYTHON
chown -hR "$owner" "$before"
systemctl start sandboxed-brave.socket
as_user systemctl --user restart brave-ready.service || true
echo "Copied. The Mac's earlier files are in $before"
ROOT
)

copy_brave() {
  local age recipient key tools mac_age mac_python
  local python='with builtins.getFlake "nixpkgs"; legacyPackages.${builtins.currentSystem}.python3.withPackages (p: [ p.secretstorage ])'
  echo "Preparing ..."
  age=$(nix build --no-link --print-out-paths nixpkgs#age)/bin/age
  tools=$(nix build --no-link --print-out-paths --impure --expr "$python")
  mac_age=$(on_mac nix build --no-link --print-out-paths nixpkgs#age)/bin/age
  mac_python=$(on_mac nix build --no-link --print-out-paths --impure --expr "$(printf %q "$python")")/bin/python3
  recipient=$(on_mac cat /etc/ssh/ssh_host_ed25519_key.pub)

  on_mac 'rm -rf ~/.cache/copy-logins && mkdir -p -m 0700 ~/.cache/copy-logins'
  trap 'on_mac "rm -rf ~/.cache/copy-logins"' EXIT
  key='
import secretstorage, sys
label = {"application": "brave", "xdg:schema": "chrome_libsecret_os_crypt_password_v2"}
items = list(secretstorage.search_items(secretstorage.dbus_init(), label))
if not items:
    sys.exit("No key of Brave in this keyring.")
items[0].unlock()
sys.stdout.buffer.write(items[0].get_secret())'
  "$tools/bin/python3" -c "$key" | "$age" -r "$recipient" | on_mac 'cat > ~/.cache/copy-logins/key.age'

  echo "Password or security key of the PC:"
  sudo bash -c "$export_brave" | "$age" -r "$recipient" | on_mac 'cat > ~/.cache/copy-logins/profile.age'

  echo "Password of the Mac. Brave closes there and starts again:"
  ssh -t "${options[@]}" "$USER@$mac" "sudo bash -c $(printf %q "$import_brave") import $(printf '%q ' \
    "/home/$USER/.cache/copy-logins" "$USER" "$mac_age" "$mac_python")"
}

case ${1:-all} in
  ai) copy_ai ;;
  brave) copy_brave ;;
  all) copy_ai; copy_brave ;;
  *) sed -n '2,/^set /{/^#/s/^# \{0,1\}//p}' "$0"; exit 1 ;;
esac
