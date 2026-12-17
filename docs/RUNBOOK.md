# Runbook

**Deployed on Railway on 2026-12-16, by hand in the dashboard** (see the next section). What that
deployment confirmed: both images build, the migration runs before the start, `/ready` answers
`ready`, the site reaches the API, and both documents were loaded (steps 7 and 8 as written below).
Not rehearsed on Railway: `railway config plan` and `apply` (`.railway/railway.ts` has never been
applied), the check of step 6, the smoke test, backups, a restore, a reindex.

## The project as it was created

The owner created the project in the dashboard, one piece at a time, with `.railway/railway.ts` as
the list of settings and variables. Wherever this runbook says "plan and apply", change the same
setting in the dashboard instead.

| Piece | How | Notes |
|---|---|---|
| `Postgres` | Database, PostgreSQL | Its volume and variables are created by Railway. |
| `qdrant` | Docker image `qdrant/qdrant:v1.20.4` | Volume mounted at `/qdrant/storage`; no public domain; `QDRANT__SERVICE__HOST=::` and a typed `QDRANT__SERVICE__API_KEY`. |
| `files` | Bucket | Create it before the backend, which does not start without its five variables. |
| `rodion` (the `api` of this runbook) | GitHub repository, root directory `backend` | Pre-deploy command `alembic upgrade head`, healthcheck `/health`, one replica, `PORT=8000`, public domain on 8000. Variables: those of `api` in `.railway/railway.ts`, with `GEMINI_MODEL=gemini-3.5-flash-lite` (free-tier key) and `EMBEDDING_CACHE_PATH=/data/embedding-cache.sqlite`. |
| `web` | Same repository, root directory `frontend` | Healthcheck `/`, `PORT=8080`, public domain on 8080, `VITE_API_URL=https://<domain of the API>`. |

In the commands below, `--service api` is `--service rodion` in this project.

`CORS_ORIGINS` on the backend is the address of the site, typed out
(`https://<domain of web>`, no path): the reference `${{web.RAILWAY_PUBLIC_DOMAIN}}` did not give
the right value on the first try. It takes several addresses separated by commas.

**A shell opened with `railway ssh` is not the application's environment.** It has the service's
variables, but its `python` is the system's, without the application's packages. Always type
`/srv/.venv/bin/python`.

## First deployment from `.railway/railway.ts` (never done)

Before you start: the code is on GitHub, `vat.yaml` is verified, and you have a paid Gemini key.

1. **Prepare.** Put the repository name in `.railway/railway.ts` (`REPO`). Then:

   ```bash
   npm install -g @railway/cli
   railway login
   railway init          # a new, empty project
   npm --prefix .railway install
   railway config plan
   ```

2. **Read the plan.** Expect a database, a bucket, a volume and three services (`qdrant`, `api`,
   `web`). Check that the root directories are `backend` and `frontend`, and that `qdrant` has no
   public domain. Then `railway config apply`.

3. **Set the Gemini key** for `api` in the dashboard (Variables). Never put it in the repository.

4. **Create the two public addresses:**

   ```bash
   railway domain --service api --port 8000
   railway domain --service web --port 8080
   ```

   Check the ports in the deployment logs: if Railway sets `PORT`, the services listen on that one.

5. **Redeploy `api`, then `web`,** from the dashboard. Each needs the other's address, which did not
   exist during the first deployment, so failures before this point are expected. `web` reads the
   address of the API when it is *built*: a restart is not enough.

6. **Check:** `https://<api>/ready` answers `ready`.

   Then check that failed attempts are counted per caller. `CLIENT_IP_HEADER` is `X-Real-IP`, which
   Railway's edge is said to overwrite; this sends 41 wrong invitation codes, each claiming another
   address:

   ```bash
   for i in $(seq 1 41); do
     curl -s -o /dev/null -w "%{http_code} " https://<api>/auth/register \
       -H "Content-Type: application/json" \
       -H "X-Real-IP: 198.51.100.$i" -H "X-Forwarded-For: 198.51.100.$i" \
       -d '{"email":"check@example.org","password":"0123456789ab","invite_code":"wrong"}'
   done
   ```

   Expect forty `403`, then `429`: the claimed addresses were ignored. Forty-one `403` means the
   header reaches the API as the caller wrote it: do not invite anyone, and find which header
   Railway sets itself (the deployment's HTTP logs show the headers). Your own address is then
   refused for new registrations for 15 minutes; sign-in is not affected.

7. **Create the administrator.** The password is asked for and does not stay in the history:

   ```bash
   railway ssh --service api -- /srv/.venv/bin/python -m app.cli.create_user you@example.org --admin
   ```

   Not tried on Railway: on 2026-12-16 the owner signed in through the site instead (an account
   registered with the invitation code is not an administrator).

8. **Load the documents,** from inside the network since Qdrant is private. The ministry's site does
   not answer Railway's servers (connection timed out, 2026-12-16), so the files are sent from a
   machine that has them in `corpus/`. From the classic Windows prompt (`cmd`; PowerShell cannot
   feed a file into a command) or any Unix shell, in the project folder:

   ```bat
   railway ssh "cat > /tmp/cgi.pdf && sha256sum /tmp/cgi.pdf" < corpus\CGI-2026-FR.pdf
   railway ssh "cat > /tmp/loi988.pdf && sha256sum /tmp/loi988.pdf" < "corpus\Loi 9-88 relative aux obligations comptables des commerçants.pdf"
   ```

   Compare each checksum with `corpus/README.md`. Then, in a shell opened with `railway ssh`:

   ```bash
   /srv/.venv/bin/python -m app.cli.ingest /tmp/cgi.pdf --doc-id CGI_2026 --edition-year 2026 \
     --doc-type tax_code --title "Code Général des Impôts" --effective-from 2026-01-01 \
     --source-url https://www.finances.gov.ma/Publication/dgi/2025/CGI-2026-FR.pdf
   /srv/.venv/bin/python -m app.cli.ingest /tmp/loi988.pdf --doc-id LOI_9_88 --edition-year 2026 \
     --doc-type law --title "Loi n° 9-88 relative aux obligations comptables des commerçants"
   ```

   Expect 372 articles, no gap, 856 chunks for the code (about ten minutes on a free-tier key), and
   26 articles, 28 chunks for the law. If a run stops, run the same command again: the passages
   already embedded are kept until the next deployment. The originals are kept in the bucket.

9. **Smoke test** from your machine. It signs in, asks a question, calculates, uploads an invoice,
   downloads a report, and deletes what it created:

   ```bash
   cd backend
   SMOKE_EMAIL=… SMOKE_PASSWORD=… uv run python -m app.cli.smoke --base-url https://<api>
   ```

10. **Turn on backups** for the database and Qdrant volumes (service, Backups tab). They are not on
    by default on every plan. Invite people with the generated `INVITE_CODE` of `api`.

## Routine

| Task | How |
|---|---|
| Deploy | Push to `main`. Migrations run first; if they fail, the old version stays. |
| Go back | Service, Deployments, three dots on the previous one, Rollback. Images are kept between one and fifteen days depending on the plan. The database is *not* rolled back. |
| New edition of the code | Ingest it under another `--doc-id` (`CGI_2027`) with its dates, and add its rates to `vat.yaml`. |
| Same document, corrected | Ingest again with the same `--doc-id`: it replaces the previous passages. |
| Find an error | Each response has an `X-Request-ID`; search for it in the logs of `api`. Logs never contain questions, answers or file contents. |
| Close registration | `REGISTRATION_MODE=closed` in `.railway/railway.ts`, then plan and apply. |

## Rebuild the search index

Qdrant holds nothing that cannot be rebuilt from the originals in the bucket:

```bash
railway ssh --service api -- /srv/.venv/bin/python -m app.cli.reindex
```

To change the embedding model without interruption, set `EMBEDDING_MODEL` (and
`EMBEDDING_DIMENSIONS`), then build a second collection and switch to it:

```bash
/srv/.venv/bin/python -m app.cli.reindex --collection fiscal_corpus_v2 --switch-alias
```

Between the change of variable and the switch, searches are unreliable: do it at a quiet time.

A snapshot is optional. From a shell in `api`, with the key in the `api-key` header:
`POST $QDRANT_URL/collections/fiscal_corpus_v1/snapshots`.

## Restore the database

1. Service `postgres`, Backups tab, choose the date, **Restore**.
2. Railway prepares a change that mounts the restored volume. Read it, then **Deploy**.
3. Run the smoke test. Messages and accounts created since the backup are lost.

The previous volume is kept, unmounted. Wiping a volume deletes its backups. Rehearse this once
before real users arrive. The bucket has **no** automatic backup.

## Change a secret

| Secret | How | Effect |
|---|---|---|
| `GEMINI_API_KEY` | New key in AI Studio, replace it in the dashboard, redeploy `api`, revoke the old one | None for users |
| `JWT_SECRET` | New value (`python -c "import secrets; print(secrets.token_urlsafe(48))"`), redeploy `api` | Everyone must sign in again |
| `QDRANT__SERVICE__API_KEY` | New value on `qdrant`, redeploy `qdrant` then `api` | Searches fail in between |
| `INVITE_CODE` | New value, redeploy `api` | Earlier invitations stop working |

After changing a generated secret in the dashboard, run `railway config plan` and make sure it does
not propose to replace it.

## Problems

| Symptom | Look at |
|---|---|
| `api` does not start | The first lines of its deploy log (not the build log) name every invalid variable. |
| `ModuleNotFoundError` in a `railway ssh` shell | `python` there is the system's: type `/srv/.venv/bin/python`. |
| "Service indisponible" under the sign-in form, while `/ready` answers `ready` | `CORS_ORIGINS` on the backend is not exactly the site's address. |
| `/ready` answers 503 | The body names the store that is down. |
| The site loads but signing in fails at once | `CORS_ORIGINS` on `api`, or `web` built before the API had an address (step 5). |
| "La règle … n'a pas encore été vérifiée" | `vat.yaml` is not verified (`HUMAN_TODO.md`, item 3). |
| Answers find nothing | Was the document ingested with the current embedding model? |
