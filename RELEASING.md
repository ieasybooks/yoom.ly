# Releases and hosting

Publishing a Python version and deploying the website are separate operations. The editor and API run in one service. They can be updated without a PyPI release.

## Publish a Python version

Use Conventional Commit titles and squash PRs into `main`. Release Please groups changes in one PR from `release-please--branches--main`. The first release is `0.1.0`. A `fix:` increments the patch version. Before 1.0, a breaking change such as `feat!:` increments the minor version. Explain the change and migration in the PR.

Before the first release, check these settings.

- Under **Settings → Actions → General**, allow GitHub Actions to create pull requests. The release workflow uses the built-in token to maintain the PR and dispatch CI on its branch. The CI workflow has read-only permissions.
- Restrict the GitHub `release` environment to the `main` branch. The publishing job runs in the main-branch workflow and checks out the new tag in its build job.
- Register a [pending Trusted Publisher on PyPI](https://pypi.org/manage/account/publishing/) for `yoomly` with owner `ieasybooks`, repository `yoom.ly`, workflow filename `release-please.yml` and environment `release`. For an existing project use its publishing settings. A pending publisher does not reserve the name. No PyPI token is needed.

Review the changelog, version and checks on the latest release PR commit, including the offline installations, native ARM64 run and all three browsers. **Only AliOsm should merge the release PR.** The workflow verifies the bot PR and merger before allowing Release Please to create the GitHub release and tag. It checks that the tag points to that merge, then builds the wheel and source archive. The tag, manifest and both distributions must agree with `pyproject.toml`. Both archives are installed and tested offline. The publishing job sends those same artifacts to PyPI via OIDC.

If someone else merges the release PR, publication stops. An untagged merged PR with the `autorelease: pending` label also prevents the next release PR. First confirm that no tag or package was created. Revert the unintended release changes through review, remove the pending label from the mistaken merge and rerun Release Please on the corrected main commit. Review the new bot PR before merging.

If publication fails after tagging, check the files already on PyPI before retrying. Released files are immutable. Never move a released tag. If both files are present, verify their checksums and stop. If only one file is present, investigate the partial upload before doing anything else.

When neither file reached PyPI, fix any external setup and have AliOsm rerun the failed build or publish job on the original run. If the release job itself failed after creating the GitHub release, or the workflow needed a fix, use **Actions → Release please → Run workflow** on `main` as AliOsm. Enter the existing tag, for example `v0.1.0`. This skips Release Please, verifies the published bot release and the original merge by AliOsm, and checks that the tag still points to that commit. The same build, offline tests and Trusted Publishing steps run against the tagged source. This operation does not deploy the website.

## Configure production once

1. Point `yoom.ly` directly at the ARM64 host running Kamal Proxy. Check every published A and AAAA record. The proxy needs ports 80 and 443 for HTTPS. If there is another proxy or CDN in front, verify the client address path before opening traffic. Configure any alternate domain redirect separately.
2. Restrict the `production` environment to branch `main`. Require review by `AliOsm`, allow self-review for this manual workflow and disable administrator bypass. Keep deployment values in this environment. No production environment or credentials are needed by CI.
3. Set `GCP_PROJECT`, `GCP_ZONE`, `GCP_VM` (the instance name), `GCP_WORKLOAD_IDENTITY_PROVIDER` and `GCP_SERVICE_ACCOUNT` as production environment secrets. Authorize this repository's `kamal-run.yml` on `main` in `production` for Workload Identity, the IAP SSH tunnel and the vault's `GCP_VM_1_SSH_KEY`. The `ubuntu` user needs Docker access. The built-in job token pushes and pulls `ghcr.io/ieasybooks/yoomly`. Grant this repository Actions access if the package already exists.
4. Check the running proxy image with `docker inspect --format '{{.Config.Image}}' kamal-proxy`. Kamal 2.12.0 requires Kamal Proxy v0.9.2 or newer. Coordinate any upgrade separately because rebooting a shared proxy briefly interrupts other services.

## Persistent storage

The first **Kamal Run** handles storage automatically. Kamal mounts `/home/ubuntu/yoomly/data` at `/data`. Docker creates the host directory if it is missing. The launcher makes an empty mount private to UID and GID 10001, then drops privileges before loading Yoomly. The service creates `counts.sqlite3` with owner-only access and initializes its tables.

Keep this same directory, including SQLite's WAL and shared memory files, through deployments and rollbacks. A completely empty mount starts a new database. A missing mount, a nonempty mount missing its database or a failed write prevents cutover. Startup tests a count update and rolls it back. Daily counts stay on this disk indefinitely and can grow without bound. Losing the disk can erase them. See [hosted query counts](README.md#hosted-query-counts).

## Run or roll back the service

AliOsm starts **Actions → Kamal Run → Run workflow** on `main` and approves the production environment. A merge, tag or published release never starts this workflow. Only the original operator can rerun it.

| Command | Revision input | Effect |
| --- | --- | --- |
| `deploy` | Leave blank | Build the selected main commit natively on ARM64, deploy it through Kamal Proxy and prune old versions. |
| `redeploy` | Leave blank | Build and deploy the selected main commit again using the existing proxy. |
| `rollback` | Full 40-character SHA | Switch back to a retained container with the same persistent mount. |

Keep the commit SHA from each successful run. A rebuild of the same commit can pick up a newer Python base image or dependency versions. To restore a previous image, use `rollback`. Kamal retains three old containers during pruning. Check availability before a rollback. The workflow compares the running version with the requested revision so an unavailable version fails the job. If a replacement fails readiness, verify the previous revision is still serving traffic.

### Check the live route after a deployment

- Check `https://yoom.ly/health`, the certificate, the editor and a synthetic `POST /v1/suggest` for `keef`. Expect `كيف` first.
- On Wi-Fi, use a short burst of synthetic queries from a computer to confirm HTTP 429 with `Retry-After`. While that address is limited, confirm that a phone on separate mobile data can still get HTTP 200. Devices using the same public IP share their allowance.
- Kamal Proxy forwards client addresses. The container resolves `kamal-proxy` through Docker DNS and accepts the rightmost forwarded address only from that peer. Confirm this is the actual external client address. Proxy access logs can include addresses and request metadata separately from the application counts.
- Confirm the synthetic count increments on the persistent volume across a restart or change of version. Keep the database and its contents off the public repository and out of logs.

## CI rehearsals

The `versions` job uses the first two feature merges and simulated follow-up commits with Release Please. The `rollout` job uses a disposable ARM64 runner with a loopback SSH server, registry, real Kamal Proxy, a test hostname and synthetic data. It begins without a host directory, checks automatic initialization and permissions, then exercises restart, redeployment, two writers during an upgrade, clean shutdown and rollback. An unmounted container must refuse to start. Replacements with incomplete or read-only storage must leave the previous revision serving. Run this rehearsal only on a disposable machine without another Kamal installation. It exercises HTTP locally. Public DNS, TLS, cloud permissions and the live client address path require the production checks above.
