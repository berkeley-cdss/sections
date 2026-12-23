# Operations

How the Google Cloud projects behind Sections are set up, and where to look when something goes wrong. For how the app is built, released, rolled back and scaled, see [Deploying](deploying.md).

|  | Production | Staging | PR previews |
| --- | --- | --- | --- |
| Google Cloud project | `production-cdss-web-apps` | `staging-cdss-web-apps` | `staging-cdss-web-apps` |
| Cloud Run service (`us-west1`) | `sections` | `sections-staging` | `preview-sections-pr-<number>` |
| Deployed by | `deploy-production.yml`, from a `v*` tag | Cloud Build, from each commit on `main` | `pr-staging.yml`, from each push to a PR |
| Settings kept in | the workflow | the Cloud Run service | the workflow |
| Cloud SQL instance | `production-cdss-web-apps-1` | `staging-cdss-web-apps-2` | staging's |
| Runs migrations | when deployed by a pushed tag | yes | never |
| Canvas | bCourses | bCourses | test bCourses (`ucberkeley.test.instructure.com`) |
| Roster photos | yes | placeholders | placeholders |

seating and oh use the same two projects and the same two Cloud SQL instances, each with its own database, service accounts and secrets. Sections' database is `sections` on both instances.

## Running it

### Logs

Cloud Run sends the app's output and a line for each request to [Cloud Logging](https://console.cloud.google.com/run/detail/us-west1/sections/observability/logs?project=production-cdss-web-apps), which keeps them for 30 days. To see the last day's crashes and 5xx responses:

```
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="sections" AND severity>=ERROR' --project=production-cdss-web-apps --freshness=1d
```

When something fails unexpectedly, the page shows a reference and a time. Search the logs for the reference to find the error. In production the page leaves out the details, and on staging it shows them.

The app's own warnings have no severity in Cloud Logging, so search for their text instead. Each use of an API key, and each refused one, is logged under `sections.api_keys` (see [API](api.md)).

For staging, use its project and service in the same command.

### Errors

The server reports unexpected errors to [Sentry](https://sentry.io), in the `sections` project, from production, staging and PR previews. Each is tagged with its environment (`production`, `staging` or `preview`) and its release: the tag in production, the PR's commit in a preview, and the Cloud Run revision on staging. Every error is sent, and 1 request in 5 is traced for performance (`server/sentry.py`). Reports leave out variables, submitted forms, query strings, log lines and the addresses of requests to other services, and email addresses and database rows are cut from error messages, as any of them can hold access tokens or students' details. To reproduce an error, start from its traceback and look for the request in [the logs](#logs). Errors in the browser aren't reported.

A deployment only reports if `SENTRY_DSN` is set. The production and preview workflows take it from the repository's `SENTRY_DSN` [Actions variable](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-variables), and on staging it's set on the service ([Staging](#staging)). It isn't a secret: it only lets someone send reports, not read them.

### Alerts

There are none. If the site is down, look at the logs above and at `/health`: a 503 with a message about migrations means the database doesn't have a migration the code needs (see [Database Migrations](migrations.md)). If a release caused it, roll back (see [Deploying](deploying.md)).

### Backups

Cloud SQL backs up the production instance every day at 14:00 UTC and keeps the last 7 backups. It can also recover the instance as it was at any moment in the last 7 days (point-in-time recovery). Both are on [the instance's Backups page](https://console.cloud.google.com/sql/instances/production-cdss-web-apps-1/backups?project=production-cdss-web-apps). Staging has the daily backups, but not point-in-time recovery.

**Don't restore a backup over the production instance.** That puts back every database on it, so seating and oh would lose everything since the backup too. Clone the instance as it was at a time (in UTC) before the problem:

```
gcloud sql instances clone production-cdss-web-apps-1 sections-restore --project=production-cdss-web-apps --point-in-time=2026-01-31T17:00:00Z
```

Then copy what's needed from the clone's `sections` database into the real one, and delete the clone, which costs as much as the real instance while it exists. See Google's guides to [point-in-time recovery](https://cloud.google.com/sql/docs/postgres/backup-recovery/pitr) and to [exporting and importing](https://cloud.google.com/sql/docs/postgres/import-export).

### Secrets

These are in [Secret Manager](https://console.cloud.google.com/security/secret-manager?project=production-cdss-web-apps). There's no database password: the app signs in to Cloud SQL as its service account.

| Secret | What it is | To change it |
| --- | --- | --- |
| `sections-canvas-client-id`, `sections-canvas-client-secret` | The bCourses developer key, which signs people in | A faculty or staff member emails bcourseshelp@berkeley.edu. Only faculty and staff should ask for changes to the key (see [Canvas API Keys](../README.md#canvas-api-keys)). |
| `sections-secret-key` | Flask's `SECRET_KEY`, which signs the session cookies | Make a new random one. Everyone is signed out, and has to sign in again. API keys keep working. |
| `sections-c1c-api-username`, `sections-c1c-api-password` | The account for roster photos (see [Outbound Network](deploying.md#outbound-network)) | Ask the Cal 1 Card office. |

To put a new value in production:

1. Add it as a new version. `printf` leaves out the newline that `echo` would add to the secret, and `read -s` keeps the value out of your shell's history:

   ```
   read -rs VALUE
   printf %s "$VALUE" | gcloud secrets versions add sections-canvas-client-secret --project=production-cdss-web-apps --data-file=-
   ```
2. Deploy again, since running instances keep the value they started with: run the production workflow ("Run workflow") from the tag that's already deployed.
3. Check that you can sign in, then disable the old version in Secret Manager.

Staging and the previews have their own copies, with the same names, in `staging-cdss-web-apps`, except for the Cal 1 Card ones, which they don't use. If the developer key they use changes, add the new version there too, then deploy a new `sections-staging` revision (below) and push to any open PRs.

## Staging

The [Cloud Build trigger](https://console.cloud.google.com/cloud-build/triggers?project=staging-cdss-web-apps) for `sections-staging` runs on each push to `main`. It builds the `Dockerfile`, pushes the image to the `cloud-run-source-deploy` repository tagged with the commit SHA, and updates the service to use it. Nothing in this repository defines the trigger. Builds and their logs are in [Cloud Build's history](https://console.cloud.google.com/cloud-build/builds?project=staging-cdss-web-apps).

The trigger changes only the image. The service's variables, secrets and scaling were set by hand and carry over from one deploy to the next, so **a new variable or secret in `deploy-production.yml` or `pr-staging.yml` has to be added to staging separately**, before merging code that needs it:

```
gcloud run services update sections-staging --region=us-west1 --project=staging-cdss-web-apps --update-env-vars=NAME=value
```

For a secret, use `--update-secrets=NAME=<secret>:latest`, after letting `sections-app@staging-cdss-web-apps.iam.gserviceaccount.com` read it. To deploy a new revision without changing anything, such as to pick up a new version of a secret, use `--update-labels=redeployed=$(date +%s)`. To see the current settings:

```
gcloud run services describe sections-staging --region=us-west1 --project=staging-cdss-web-apps
```

Staging's variables are production's, except that `FLASK_ENV` is `staging`, `CLOUD_SQL_INSTANCE`, `DB_USER` and `GOOGLE_SERVICE_ACCOUNT_EMAIL` name staging's instance and account, and there are no `C1C_API_` settings, `SENTRY_RELEASE` or `TRUSTED_PROXY_HOPS`. Don't add `TRUSTED_PROXY_HOPS`: staging is reached directly, not through the [load balancer](deploying.md#load-balancer), so anyone could get around the failed API key limit with a made-up `X-Forwarded-For`. `RUN_MIGRATIONS` is always `true`.

Staging's images are deleted after 14 days, except for the 15 newest of each app's `main` builds. A release copies its image from staging, so tag a commit while its image is still there. Production keeps its own copy of each release, for rollbacks. There, images older than 30 days are deleted, except for the 10 newest, so you can roll back through the last 10 releases, and to any others from the last 30 days.

To change either rule, pass `gcloud artifacts repositories set-cleanup-policies` a file with all of the repository's rules: it replaces them all, and drops any that are missing from the file.

## One-Time Setup

The workflow can't grant itself access, so these were done once, by hand. Production doesn't deploy, or can't be used, without any one of them. seating and oh have the same setup under their own names. Redo a step only for a new project, account, secret or service.

The project, the Cloud SQL instance (with the `cloudsql.iam_authentication` flag on), the `github` workload identity pool and the [outbound network](deploying.md#outbound-network) are shared with seating and oh, and aren't covered here.

1. **The service accounts.** The app runs as `sections-app`, and the workflow deploys as `sections-gh-actions-deployer`.

   ```
   gcloud iam service-accounts create sections-app --project=production-cdss-web-apps
   gcloud iam service-accounts create sections-gh-actions-deployer --project=production-cdss-web-apps
   ```
2. **The database, and `sections-app`'s user in it.**

   ```
   gcloud sql databases create sections --instance=production-cdss-web-apps-1 --project=production-cdss-web-apps
   gcloud sql users create sections-app@production-cdss-web-apps.iam --instance=production-cdss-web-apps-1 --project=production-cdss-web-apps --type=cloud_iam_service_account
   ```

   `sections-app` must be able to create tables. As `postgres`, in the `sections` database:

   ```
   GRANT USAGE, CREATE ON SCHEMA public TO "sections-app@production-cdss-web-apps.iam";
   ```
3. **The secrets.** Make the other four the same way as this one, from the bCourses developer key and the Cal 1 Card API's username and password (see [Secrets](#secrets)):

   ```
   python3 -c 'import secrets; print(secrets.token_hex(32), end="")' | gcloud secrets create sections-secret-key --project=production-cdss-web-apps --data-file=-
   ```
4. **The image repository.** The deployer writes to production's, and reads staging's to copy each release from it.

   ```
   gcloud artifacts repositories create sections --repository-format=docker --location=us-west1 --project=production-cdss-web-apps
   gcloud artifacts repositories add-iam-policy-binding sections --location=us-west1 --project=production-cdss-web-apps --member=serviceAccount:sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/artifactregistry.writer
   gcloud artifacts repositories add-iam-policy-binding cloud-run-source-deploy --location=us-west1 --project=staging-cdss-web-apps --member=serviceAccount:sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/artifactregistry.reader
   ```
5. **GitHub's `production` environment, and who can release.** In the repository's settings, under Environments, `production` has required reviewers, who approve each deploy, and allows only tags matching `v*`. Under Rules, "Release tags: maintainers only" lets only people with the Maintain or Admin role create, move or delete those tags.
6. **GitHub sends the repository's immutable subject.** Google Cloud only lets the deployer be used by `repo:berkeley-cdss@54645544/sections@1348774563:environment:production`, which names the org and repository by ID, so a repository later created under the same name can't use it. GitHub sends that form only once this repository setting is on; otherwise it sends `repo:berkeley-cdss/sections:...`, and the first `gcloud` command fails with `iam.serviceAccounts.getAccessToken` denied.

   ```
   gh api -X PUT repos/berkeley-cdss/sections/actions/oidc/customization/sub -F use_default=true -F use_immutable_subject=true
   ```
7. **Only the `production` environment can sign in as the deployer.**

   ```
   gcloud iam service-accounts add-iam-policy-binding sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --project=production-cdss-web-apps --role=roles/iam.workloadIdentityUser --member=principal://iam.googleapis.com/projects/272077945922/locations/global/workloadIdentityPools/github/subject/repo:berkeley-cdss@54645544/sections@1348774563:environment:production
   ```
8. **The deployer can deploy the service as `sections-app`, on the subnet.** The last command lets it put the service on `cloud-run-us-west1` (see [Outbound Network](deploying.md#outbound-network)); without it, a deploy with `--subnet` is denied.

   ```
   gcloud projects add-iam-policy-binding production-cdss-web-apps --member=serviceAccount:sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/run.developer --condition=None
   gcloud iam service-accounts add-iam-policy-binding sections-app@production-cdss-web-apps.iam.gserviceaccount.com --project=production-cdss-web-apps --member=serviceAccount:sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/iam.serviceAccountUser
   gcloud compute networks subnets add-iam-policy-binding cloud-run-us-west1 --region=us-west1 --project=production-cdss-web-apps --member=serviceAccount:sections-gh-actions-deployer@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/compute.networkUser
   ```
9. **`sections-app` can reach the database and read its secrets.** Without a secret, the deploy fails with "Permission denied on secret". Grant each new secret the workflow adds to `secrets` the same way.

   ```
   for role in roles/cloudsql.client roles/cloudsql.instanceUser; do
     gcloud projects add-iam-policy-binding production-cdss-web-apps --member=serviceAccount:sections-app@production-cdss-web-apps.iam.gserviceaccount.com --role=$role --condition=None
   done
   for secret in sections-canvas-client-id sections-canvas-client-secret sections-secret-key sections-c1c-api-username sections-c1c-api-password; do
     gcloud secrets add-iam-policy-binding $secret --project=production-cdss-web-apps --member=serviceAccount:sections-app@production-cdss-web-apps.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
   done
   ```
10. **Anyone can open the service.** The first deploy creates the `sections` service private, so every visitor gets 403 until this is run, after that deploy:

    ```
    gcloud run services add-iam-policy-binding sections --region=us-west1 --project=production-cdss-web-apps --member=allUsers --role=roles/run.invoker
    ```
11. **The bCourses developer key accepts the site's address.** bCourses sends people back to `https://<site>/authorized/` after they sign in, and refuses to if the key doesn't list that address. Ask for it to be added when the site's address changes (see [Secrets](#secrets)).
