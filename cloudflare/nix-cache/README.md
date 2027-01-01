# The binary cache

The cache holds two systems, each filled by a workflow of its own so that a
computer only waits for its own: `ci` (this x86_64 PC) by the
[cache workflow](../../.github/workflows/build-cache.yml), on every push to `master`,
once each day, and after the nightly updater, which refreshes all inputs in
`flake.lock`; and `macbook` (aarch64) by the
[ARM workflow](../../.github/workflows/build-cache-arm.yml), after either of those has
finished. Their [shared job](../../.github/workflows/build-cache-system.yml) runs one
at a time for both. It builds only package outputs
missing from the configured substituters and uploads only outputs built by
GitHub Actions to the private Cloudflare R2 bucket
`abdulrahman1s-nix-cache` through an authenticated
[Worker](worker.js). The cache URL and public signing key
are declared in both [`flake.nix`](../../flake.nix) and
[`system/common.nix`](../../system/common.nix).
After the complete NixOS build and final upload succeed, the job compares
cached objects with the system and build-time dependency closures of both
systems, then prunes obsolete narinfo and NAR objects. Each system lists what it
needs in R2 (`ci/live-hashes`, `ci/macbook-live-hashes`) before it uploads, and
nothing is removed while the list of a system that has run before is missing. This runs daily and after upgrades,
including package updates that do not change `flake.lock`. Fixed-output inputs
such as source archives and firmware are uploaded and retained while the current
build needs them. Evaluation-time sources are retained so the system can still
be evaluated from the cache. Each system records its lock digest
(`ci/flake-lock-hash`, `ci/macbook-flake-lock-hash`) only after it is completely
built and uploaded.
Outputs available from other configured caches are substituted and are not
uploaded to R2. CI also enables `always-allow-substitutes` so generated NixOS
outputs can be reused instead of rebuilt on every run. Each direct package
build has a 45-minute limit, while the kernel gets 270 minutes. Failed derivation
hashes are recorded privately in R2 so later runs can continue with the
remaining packages without repeating known failures. A manually dispatched
run tries them again unless its checkbox is cleared;
changed derivations retry automatically because their store hashes change.
Completed outputs are uploaded in one-minute batches while other
packages are still building, followed by a final flush when the build step ends.
The log lists what has to be built, says every five minutes how far long builds
are (judged by the last time, kept as `ci/build-history` in R2), and shows the
end of the log and the likely cause for each failure. The job summary has a table
of all packages; full logs of failed builds are attached to the run for 14 days.

The [nightly updater](../../.github/workflows/update-nix-packages.yml) keeps the old
flake inputs when the new ones do not evaluate, and ends as failed after caching
so that this is noticed. It leaves apps alone: Nixbox updates those.

Keep public bucket URLs and custom domains disabled. The Worker requires a
read token for downloads and a separate write token for uploads. Its secrets
are `READ_TOKEN` and `WRITE_TOKEN`. GitHub Actions uses repository secrets
`NIX_CACHE_READ_TOKEN`, `NIX_CACHE_WRITE_TOKEN`, and
`NIX_CACHE_SIGNING_KEY`. The PC keeps the read token in the persisted
`~/.aws/nix-cache.netrc` file and the MacBook in an agenix secret; the Nix daemon
reads it through `nix.settings.netrc-file`. Unauthenticated requests cannot read or write R2
objects. Never commit any of these secrets.

Deploy Worker changes before enabling a workflow version that uses the pruning
endpoints. The workflow reports an error if they are unavailable.

Wait for a successful cache workflow for the committed configuration before
rebuilding a computer. Local, unpushed edits can still require local builds;
Nix also falls back to a local build if CI fails or a cache path is unavailable.
R2 storage and request usage may incur charges between daily pruning runs.
