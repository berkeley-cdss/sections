# Deploying

- **PR previews:** each pull request from a branch in this repository, except Dependabot's, is deployed as a preview on the staging project (`.github/workflows/pr-staging.yml`), and the preview's URL is commented on the PR. Previews share the staging database and never run migrations; see [Migrations and PR Previews](migrations.md#migrations-and-pr-previews).
- **Staging:** every push to `main` is built and deployed to `sections-staging` by a Cloud Build trigger in `staging-cdss-web-apps`. Each image is tagged with its commit SHA.
- **Production:** pushing a `v*` tag, or publishing a GitHub Release that creates one, runs `.github/workflows/deploy-production.yml`. It waits for a reviewer's approval in the `production` environment. The first time a commit is released, it copies staging's image of that commit, with the same digest, into the `sections` repository in `production-cdss-web-apps`. It then deploys that image to the `sections` service, so production runs exactly what staging ran. Tag a commit on `main` that staging has built.
  - To roll back, run the workflow from an older tag ("Run workflow", then choose the tag). It deploys production's own copy of that image, so it works even after staging has deleted old images. A manual run doesn't run migrations: the older code keeps working on the newer database (see [Migrations](migrations.md)), and couldn't migrate it anyway.
  - **Don't deploy a new release by hand.** Run the workflow manually only to roll back or to redeploy what's already running. A release whose migrations the database doesn't have yet would start without migrating, and the schema check (`server/schema_check.py`) would return 503 for every page, API call and `/health` until someone migrated. So a manual run first compares the tag with the commit production's running revision was deployed from, and refuses the tag if it adds migrations that commit doesn't have. A tag's push run can miss its deploy: it may be rejected, or cancelled while waiting (see below). To deploy that tag, re-run its push run from the Actions tab ("Re-run all jobs"): a re-run counts as a push, so it runs migrations.
  - **Don't roll back by re-running an older tag's push run.** For the same reason, that re-run counts as a push, so the older code runs `flask db upgrade` on a database with migrations it doesn't know. Alembic fails ("Can't locate revision"), the new revision never starts, and production stays where it was. Roll back with "Run workflow" instead.
  - A rollback runs the workflow as it was in the tag you choose, not as it is on `main`. Since that file sets the service's whole configuration, rolling back also restores that tag's scaling flags, environment variables and secrets, and an older tag may lack checks added since (such as the migration check above). Tags from before the workflow existed can't be run at all. After a rollback, compare the tag's workflow with `main`'s, and fix anything production still needs in a new release.
  - **Don't roll back to v1.0.5 or earlier.** Those tags' workflows don't set `TRUSTED_PROXY_HOPS`, so the rollback would remove it, but Cloud Run would keep the ingress setting. Every API key user would then share one failure limit (see [Load Balancer](#load-balancer)). Fix the problem in a new release instead.
  - Reject a deploy you won't approve before tagging again. A run waiting for approval holds up later ones, and a third tag silently cancels the second's run.
  - The workflow sets the service's whole configuration: a variable or secret removed from it is removed from the service.

For setting up production, staging's settings, and running the site (logs, backups and secrets), see [Operations](operations.md).

## Production Scaling

The workflow's `flags` set production's scaling. Change them there, not in the Cloud Run console, because each deploy applies them again. Removing a flag doesn't reset it, because Cloud Run keeps settings a deploy doesn't mention. To undo one, set its new value (say `--min-instances=0`).

- **Min instances 1:** one instance stays warm, so nobody waits for a cold start.
- **Concurrency 8:** each instance runs one gunicorn worker with 8 threads (see the Dockerfile), so it handles 8 requests at a time. With Cloud Run's default of 80, extra requests would queue inside a busy instance instead of starting another one.
- **Max instances 10:** each instance holds up to 8 database connections, so sections uses at most 80: one per thread, since a request uses one at a time. `server/config.py` caps the pool at that (`pool_size` is `GUNICORN_THREADS`, no overflow), so more threads or `WEB_CONCURRENCY` workers raise it. `production-cdss-web-apps-1` allows 200 (`max_connections`), shared with oh (up to 90) and seating. While a deploy shifts traffic, the old revision's instances keep their connections, so a deploy during a rush can briefly need twice as many. Avoid releasing while enrollment is open.

Python runs one thread at a time per worker, so an instance's throughput is set by CPU, not threads. A course page load (`refresh_state`) takes about 100 ms for CS 61A's 1,700 students and 120 sections, so an instance serves about 10 a second. Ten instances serve about 100 a second.

`scripts/load-test.py` checks this against a deployment. It acts as a course's students through the API, using a course admin's API key: it loads pages, and with `--enroll` it joins and leaves sections, as students do when self-enrollment opens. With `--enroll`, a student only joins a type of section they aren't in, and leaves it again if they got in, so enrollments end as they started (it lists anyone it couldn't take back out). They change while it runs, though, so don't use `--enroll` on a course students are using. See the script's help (`--help`) for its options.

## Load Balancer

Production is reached at `sections.berkeley.edu` through the `cdss-web-apps` external Application Load Balancer in `production-cdss-web-apps`, shared with oh (`oh.berkeley.edu`) and seating (`seating.berkeley.edu`). Its URL map sends each host to its service's serverless network endpoint group (`sections-neg` here). The workflow's `--ingress=internal-and-cloud-load-balancing` lets the internet reach the service only through the load balancer, so the `run.app` URL returns 404 from outside. It also admits internal traffic: a workload in the project, such as a service on `cdss-web-apps-vpc`, can still call the `run.app` URL directly and choose its own `X-Forwarded-For`.

The load balancer itself was made by hand, once, for all three apps: the address `cdss-web-apps-ip`, the URL map `cdss-web-apps-url-map` (any other host is redirected to `sections.berkeley.edu`), the proxies `cdss-web-apps-https-proxy` and `cdss-web-apps-http-proxy` (whose URL map `cdss-web-apps-http-redirect` sends every request to HTTPS), their forwarding rules, and the certificate map `cdss-web-apps-cert-map`. These commands make this app's part:

```
P=production-cdss-web-apps
gcloud compute network-endpoint-groups create sections-neg --region=us-west1 --network-endpoint-type=serverless --cloud-run-service=sections --project=$P
gcloud compute backend-services create sections-backend --global --load-balancing-scheme=EXTERNAL_MANAGED --protocol=HTTP --project=$P
gcloud compute backend-services add-backend sections-backend --global --network-endpoint-group=sections-neg --network-endpoint-group-region=us-west1 --project=$P
gcloud compute url-maps add-path-matcher cdss-web-apps-url-map --path-matcher-name=sections --default-service=sections-backend --new-hosts=sections.berkeley.edu --global --project=$P
gcloud certificate-manager dns-authorizations create sections-dns-auth --domain=sections.berkeley.edu --project=$P
gcloud certificate-manager certificates create sections-cert --domains=sections.berkeley.edu --dns-authorizations=sections-dns-auth --project=$P
gcloud certificate-manager maps entries create sections-entry --map=cdss-web-apps-cert-map --hostname=sections.berkeley.edu --certificates=sections-cert --project=$P
```

Campus DNS for `berkeley.edu` holds two records for `sections.berkeley.edu`, and both need to stay:

- **`sections.berkeley.edu`**, an A record to the load balancer's address (`cdss-web-apps-ip`).
- **`_acme-challenge.sections.berkeley.edu`**, a CNAME that lets Google issue and renew the certificate, `sections-cert`. Without it, the site keeps working until the certificate expires, then browsers show security warnings. To see the value it should have, run `gcloud certificate-manager dns-authorizations describe sections-dns-auth --project=production-cdss-web-apps`.

`gcloud certificate-manager certificates describe sections-cert --project=production-cdss-web-apps` shows the certificate `ACTIVE` once both resolve; until then, HTTPS to the host fails.

The load balancer adds `<client address>, <load balancer address>` to `X-Forwarded-For`, so the workflow sets `TRUSTED_PROXY_HOPS=1`: the failed API key limit (see [API](api.md)) counts attempts against the entry before the load balancer's. The two settings go together:

- With ingress open, someone calling the `run.app` URL with a made-up `X-Forwarded-For` would be counted under that made-up address, and could send a new one with each guess.
- With `TRUSTED_PROXY_HOPS=0` behind the load balancer, every request would be counted under the load balancer's address, so 10 bad attempts from anyone would lock out every API key user for 15 minutes.

To check the setting, send a request with a bad key and a made-up address from a machine whose public address you know:

```
curl -X POST -H "Authorization: Bearer sections_bad" -H "X-Forwarded-For: 1.2.3.4" https://sections.berkeley.edu/offerings/<bCourses course id>/api/sudo/refresh_state
```

The `sections.api_keys` log line `refused POST ... from <address>` should show your address, not `1.2.3.4` or a Google one. If it doesn't, log `X-Forwarded-For` for a moment and set `TRUSTED_PROXY_HOPS` to the number of entries after your address. Staging and PR previews are reached directly, so they keep the default, 0.

## Outbound Network

Roster photos come from the Cal 1 Card API (C1C), which only answers allowlisted addresses. Cloud Run's outbound requests normally leave from addresses Google picks, so production sends all of them through a Cloud NAT with one fixed address, which C1C allowlists. The workflow's `--network`, `--subnet` and `--vpc-egress=all-traffic` flags do that (Direct VPC egress). Every outbound request goes that way, including Canvas and Cloud SQL, which work the same through it.

These were made by hand in `production-cdss-web-apps`, region `us-west1`, and shared with any other service that needs a fixed address:

- VPC network `cdss-web-apps-vpc`, with subnet `cloud-run-us-west1` (`10.8.0.0/24`, Private Google Access on). Each instance takes an address or two from it, including the old revision's while a deploy shifts traffic.
- Static address `cdss-web-apps-egress-ip`, the one C1C allowlists. It's not the load balancer's address, which only receives requests.
- Cloud Router `cdss-web-apps-router` and Cloud NAT `cdss-web-apps-nat`, which logs only errors.

Staging and PR previews have no fixed address, so C1C would refuse them: they have no C1C settings and show placeholder photos. Local development uses made-up photos (`MOCK_C1C`).

The C1C settings are `C1C_API_DOMAIN` in the workflow's `env_vars` and two secrets in `production-cdss-web-apps`, `sections-c1c-api-username` and `sections-c1c-api-password`, which `sections-app` needs Secret Manager Secret Accessor on, like the others. A deploy fails if a secret it names doesn't exist.
