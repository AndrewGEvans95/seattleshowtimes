# Seattle Showtimes

[Seattle Showtimes](https://seattleshowtimes.com/) combines Seattle cinema listings into one schedule. **Pushing to `main` does not deploy the site.** Connect to the server over SSH and update its checkout from [`AndrewGEvans95/seattleshowtimes`](https://github.com/AndrewGEvans95/seattleshowtimes) on GitHub.

## Share a screening

In either schedule view, **Share** offers **Copy showtime link** and **Create invite**.
Shared links use the existing screening ID and highlight the selected showtime.
The linked film title opens the venue page.
**Create invite** opens an editable draft on The Invite with the Seattle skyline.
Only the public ID, title, UTC start, cinema and available film URL travel in the link fragment.
The sites share no accounts, guests or RSVP data.

## Egyptian ticket estimates

For individual PromoTix screenings with one ticket type, the first inventory reading starts tracking. Later readings show the net decrease since that time in Seattle. Holds, refunds and changes in the number of tickets offered can affect this estimate. An increase above the starting quantity starts a new tracking period. The 0% filter only uses confirmed percentages.

Keep `data/egyptian_inventory.json` on the server across deployments. It holds the initial inventory and timestamp by screening, event and ticket type. Deleting it restarts tracking. A failed ticket check leaves the baseline intact. Stranger Tickets listings show availability only.

## Deploy from this Mac

Use this procedure for an existing production server. For a new droplet, follow [the initial setup guide](deploy/setup.md). A documentation-only change needs no service restart or production update.

| Component | Where it runs |
| --- | --- |
| Local checkout | `~/Documents/seattleshowtimes` on this Mac, using zsh |
| Production | DigitalOcean Ubuntu droplet, `root@143.110.224.241`, checkout at `/var/www/seattleshowtimes` |
| Frontend | Nginx serves `frontend/` directly. There is no build step. |
| API | Nginx proxies `/api/` to FastAPI on `127.0.0.1:8000`. The systemd unit `seattleshowtimes` runs as `www-data`. |
| Listings | `backend/scheduler.py` runs the scrapers. The server writes `data/showtimes_cache.json` locally. Never copy the Mac's cache or virtual environment to production. |

Run the commands below on the **Mac**. Blocks starting with `ssh` run the quoted commands on the server. If your agent starts a new shell for each tool call, carry the actual values of `TARGET`, `HOST`, and `SOCK` forward. Do not create a new socket between steps.

### 1. Test and publish the intended commit

```sh
cd ~/Documents/seattleshowtimes
git status --short --branch
git remote get-url origin
git diff
git diff --cached
.venv/bin/python -m unittest discover -v
node --check frontend/app.js
node --test tests/sharing.test.mjs
```

If the environment is missing, run `python3 -m venv .venv` and `.venv/bin/python -m pip install -r requirements.txt`. For a live local scrape, also run `.venv/bin/python -m playwright install --only-shell chromium` and start `.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`.

Review the changes, stage only the intended files, and commit them on `main`. Check that `origin` points to the repository above. Stop on a failed test, unexpected changes, or a rejected push. Never force-push a deployment.

```sh
test "$(git branch --show-current)" = main && git push origin main
TARGET=$(git rev-parse HEAD)
printf 'Target commit %s\n' "$TARGET"
git ls-remote origin refs/heads/main
```

The two commit hashes must match. If the commit is already on GitHub, skip the push and still check the hashes.

### 2. Open a temporary SSH session

The default SSH key on this Mac was rejected during the last deployment. The following workflow lets the owner enter the server password in Terminal without sharing it with the agent. Confirm that the domain still resolves to the expected IP and that the saved host key is present. Investigate any mismatch before connecting.

```sh
HOST=root@143.110.224.241
dscacheutil -q host -a name seattleshowtimes.com
ssh-keygen -F 143.110.224.241
```

If key-based login works, the agent can run the generated command directly. Otherwise, give the owner the **exact line printed below** to run in a separate Terminal window on this Mac. Only the owner enters the password, directly at the SSH prompt. Do not put credentials in chat, scripts, or the repository.

```sh
DEPLOY_DIR=$(mktemp -d /tmp/seattleshowtimes.XXXXXXXX) || exit 1
SOCK="$DEPLOY_DIR/deploy.sock"
printf 'ssh -fMN -o StrictHostKeyChecking=yes -o ControlPersist=20m -S %s %s\n' "$SOCK" "$HOST"
```

Wait for Terminal to return to its prompt. Verify that the session is ready before deploying.

```sh
ssh -S "$SOCK" -O check "$HOST"
```

Expect `Master running`. If the socket is missing, check for a pending password prompt, a different socket path, or an expired session. The directory is unique to this deployment.

### 3. Inspect production and fast-forward to the tested commit

```sh
ssh -S "$SOCK" -o BatchMode=yes "$HOST" bash -se -- "$TARGET" <<'REMOTE'
cd /var/www/seattleshowtimes
test "$(git branch --show-current)" = main
git status --short --branch
test -z "$(git status --porcelain)"
systemctl is-active seattleshowtimes
git fetch origin main
test "$(git rev-parse FETCH_HEAD)" = "$1"
previous=$(git rev-parse HEAD)
printf 'Previous production commit %s\n' "$previous"
git diff --name-status "$previous" "$1"
git merge --ff-only "$1"
test "$(git rev-parse HEAD)" = "$1"
REMOTE
```

Save the previous commit for recovery. Stop if any check fails. Preserve server edits and investigate branch divergence or a moving `main` before retrying. **Frontend files become public as soon as the checkout changes.**

### 4. Apply dependencies and restart only what changed

For frontend-only updates, skip to verification. For backend updates, review the changed paths from step 3 and handle these cases before restarting.

- **`requirements.txt`** — Run `.venv/bin/python -m pip install -r requirements.txt` in the server checkout. If Playwright changed, run `PLAYWRIGHT_BROWSERS_PATH=0 .venv/bin/python -m playwright install --only-shell chromium` there too. Central Cinema needs this browser. See [initial setup](deploy/setup.md) for OS libraries.
- **`deploy/seattleshowtimes.service`** — Compare the deployed unit with the tracked file. Preserve any intentional server overrides. To install the reviewed unit, run `install -m 644 deploy/seattleshowtimes.service /etc/systemd/system/seattleshowtimes.service`, then `systemctl daemon-reload`.
- **`deploy/nginx.conf`** — Merge the intended changes into `/etc/nginx/sites-available/seattleshowtimes`. Preserve Certbot's HTTPS configuration. Run `nginx -t && systemctl reload nginx` after editing.

For the commands above, use `ssh -S "$SOCK" -o BatchMode=yes "$HOST" 'cd /var/www/seattleshowtimes && ...'` with the relevant command in place of `...`. Run the following block for backend, dependency, or service changes.

```sh
ssh -S "$SOCK" -o BatchMode=yes "$HOST" bash -se -- "$TARGET" <<'REMOTE'
cd /var/www/seattleshowtimes
test "$(git rev-parse HEAD)" = "$1"
sudo -u www-data test -w data
sudo -u www-data env PLAYWRIGHT_BROWSERS_PATH=0 .venv/bin/python -m unittest discover -v
systemctl restart seattleshowtimes
systemctl is-active seattleshowtimes
REMOTE
```

### 5. Verify the public site

Open [the live schedule](https://seattleshowtimes.com/) and exercise the changed feature on desktop and mobile. Check the HTML, JavaScript, or CSS you changed. For scraper changes, compare actual dates, times, locations, and links against the venue's calendar.

```sh
curl -fsS https://seattleshowtimes.com/ -o /dev/null
curl -fsS https://seattleshowtimes.com/api/showtimes | python3 -c '
import collections, json, sys
data = json.load(sys.stdin)
counts = collections.Counter(s["venue"] for s in data["showtimes"])
for venue, updated in data["last_updated"].items():
    print(venue, counts[venue], updated)
print("Stale venues", data["stale_venues"])
'
ssh -S "$SOCK" -o BatchMode=yes "$HOST" 'journalctl -u seattleshowtimes -n 50 --no-pager'
```

With cached listings the API responds immediately while scrapers refresh in sequence. With an empty cache, startup waits for the first scrape. Allow several minutes for Central Cinema, which runs last. Repeat the checks until the relevant UTC `last_updated` values advance past the restart. Check `stale_venues`, logs, and unexpected zero counts. A timestamp can advance even when a scraper fails. Avoid repeatedly restarting or calling `POST /api/refresh` during startup.

If the service fails, check `systemctl status seattleshowtimes --no-pager`, the journal, and `/var/log/nginx/error.log`. For a bad release, review `git diff <previous-commit> HEAD` on the server. Revert the offending commit on the Mac with `git revert <commit>`, then test, push, redeploy, and verify again. Restore any changed dependencies or server configuration as needed.

### 6. Close the session

When finished, including after a failed deploy, close the temporary session you created. Report the deployed commit, checks performed, and any unresolved problems.

```sh
ssh -S "$SOCK" -O exit "$HOST" && rmdir "$(dirname "$SOCK")"
```
