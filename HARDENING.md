# Release plan

Run the regression suite after each stage. Preserve the local SQLite setup.

1. Patch dependencies and separate development and production settings. Review every deployment warning and document any remaining domain decisions.
2. Limit account and upload requests. Verify throttling, role isolation and normal sign-in.
3. Bound document and model workloads. Verify invalid inputs, budget limits and failure rollback.
4. Move generation to a durable queue in production. Check duplicate submissions, retries and teacher approval.
5. Verify all ten review areas against the release checklist. Record external checks that still need staging.

## Evidence for the ten review areas

These are local acceptance criteria for a project review. Production sign-off requires a staging deployment.

| Area | Acceptance criterion | Evidence or remaining check |
| --- | --- | --- |
| Architecture | Separate web, generation and worker responsibilities | A management command claims existing ProcessingJob rows. Outline persistence runs in one transaction. |
| Authentication | Limit excessive attempts while preserving login | Local tests cover admin and ordinary login, registration, isolation by IP and window expiry. |
| Authorization | Restrict uploads and approvals | Tests cover another teacher, students, archived courses, POST enforcement and repeat approval. |
| Database design | Enforce document uniqueness and avoid duplicate jobs | Existing constraints and new retry tests pass on SQLite. Run the PostgreSQL job before release. |
| Security configuration | Protect authenticated traffic and production secrets | Production client checks verified HTTP redirection, the HSTS header and Secure CSRF cookie. Two HSTS warnings remain. |
| PDF ingestion | Reject invalid or oversized inputs and bound extracted text | Tests cover invalid PDFs, page and character limits. Initial structural validation still runs in the web process. |
| AI integration | Bound generation and let the owner verify output | Mocked tests cover API failures, batch caps and approval. Validate accuracy on representative authorized material before rollout. |
| Scalability | Keep generation outside production HTTP requests | Queue and retry tests pass locally. Measure concurrent workers against PostgreSQL and Redis in staging. |
| Automated testing | Preserve account, catalogue and ingestion tests | Run the commands below. CI also exercises disposable PostgreSQL and Redis services. |
| Production readiness | Verify the deployment, service health and recovery | Production settings and CI are provided. Live TLS, service connectivity, capacity and backup restoration remain unverified. |

## Local verification

Use the activated virtual environment. Leave DJANGO_SETTINGS_MODULE unset for local development.

```sh
python -m pip install -r requirements.txt
python -m pip check
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test --noinput
```

Local SQLite and synchronous generation remain the defaults. To exercise the queue, set HANDOUT_QUEUE=true for the web process and run `python manage.py process_handouts` in another terminal. The worker and web process must share the database and private storage. Use `--once` to claim at most one job.

## Production runbook

1. Create a staging PostgreSQL database and a dedicated Redis cache. Set DJANGO_SETTINGS_MODULE=config.production in the environment **before** starting Django. Supply the values shown in .env.example, including a randomly generated secret of at least 50 characters, explicit hostnames and an OpenAI key. PostgreSQL defaults to verify-full. Configure the CA and use authenticated Redis over TLS.
2. Back up the database and private files together. Restore into staging and verify record counts and sample documents before switching a populated site. Switching settings does not transfer SQLite data. Email uniqueness remains application-level. Check existing email duplicates before relying on email as an identifier.
3. Run `python manage.py check --deploy`, `python manage.py migrate` and `python manage.py collectstatic --noinput` against the intended environment. Serve only staticfiles publicly. Mount data/private_media privately on both web and worker instances.
4. Serve config.wsgi with a production WSGI server. The HTTPS endpoint must pass an accurate scheme and client REMOTE_ADDR. At a reverse proxy, overwrite untrusted headers and ensure the server receives the real scheme and client address. Set an upload body limit allowing for multipart overhead, request timeouts and CPU and memory limits. Confirm HTTP redirects once and HTTPS login succeeds.
5. Supervise `python manage.py process_handouts` separately. Each worker processes one job at a time. Monitor queue age, failed jobs and API spending. A new claim marks jobs running longer than an hour failed. Restart unhealthy workers. Re-upload the same PDF to retry failed generation. Retrying can incur additional provider charges.
6. Before release, run the integration workflow, check concurrent imports and role isolation, confirm backups can be restored, and test a rollback. Stop workers before rolling back. Restore the prior application configuration and its matching database and private file snapshot if necessary.

### Operational limits

The defaults allow 20 login submissions per IP per five minutes across admin and regular login, 10 registration submissions per IP per hour, and 10 upload attempts per authenticated teacher per UTC day. These are fixed windows and include failed submissions. Tune for shared campus addresses. The development cache is process-local. Production uses Redis.

Default limits per PDF are 25 MiB, 600 pages, 300,000 extracted characters and 10 model requests with up to 6,000 output tokens each. There are no automatic provider retries. These caps do not guarantee a dollar budget. Set independent billing alerts. Only use material authorized for third-party processing. Generated records start unverified. Approval marks the linked lectures and their topics verified and records the reviewer. Future student content queries must explicitly require verified material.

### Deployment warnings

HSTS starts at 300 seconds. W005 and W021 remain intentional while subdomain HTTPS coverage and domain ownership are unverified. Only configure DJANGO_HSTS_SUBDOMAINS=true after verifying every subdomain. Treat DJANGO_HSTS_PRELOAD=true as a separate domain decision after meeting preload requirements. Neither option is necessary for local development.
