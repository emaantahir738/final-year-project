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
| Scalability | Bound catalogue queries, batch writes and keep generation outside production HTTP requests | Local tests cover query budgets, concurrent reads, queue recovery and review links. CI tests PostgreSQL row locking. Measure sustained throughput in staging. |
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

### Security checks

The security workflow audits pinned Python dependencies and runs Bandit on pushes, pull
requests and weekly. To repeat the checks in a separate virtual environment, run

```sh
python -m pip install pip-audit==2.10.1 bandit==1.9.4
python -m pip_audit --strict --disable-pip --no-deps -r requirements.txt
python -m bandit -r apps config -x tests -ll
```

Keep transitive dependencies pinned because this audit checks the supplied versions directly.
Run the audit on Windows as well for packages with Windows-only markers. Bandit fails the
workflow on medium or high severity findings. Omit `-ll` to review low severity matches.

The HTML policy permits same-origin scripts and the current external stylesheets, fonts and
background image. Keep event handlers in static JavaScript. The PDF preview uses a
same-origin frame. Authenticated responses carry private, no-store cache directives.
Queued handouts and outlines are checked against the upload digest before processing.

### Performance regression checks

Run `python manage.py migrate` to install the catalogue indexes, then run
`python manage.py test apps.courses.tests.test_performance apps.ingestion.test_worker`.
The test database contains synthetic data and the tests do not contact OpenAI.

| Local SQLite measurement for 60 lectures and 600 topics | Before | After |
| --- | ---: | ---: |
| SQL statements to insert generated lectures and topics | 662 | 8 |
| SQL statements to duplicate the course | 126 | 13 |
| SQL statements to display the course | 7 | 8 |
| First course response, uncompressed HTML | 1,506,093 bytes | 254,434 bytes |

The first response now shows 10 lectures. The extra query counts lectures for pagination.
Pending reviews remain complete across pages, so many outstanding reviews can increase response size.
The unchanged draft comparison takes two SQL statements, excluding job handling and file validation.
Query budgets allow for backend differences. A smoke test exercises four simultaneous readers
across six pages each. These checks do not measure production capacity.

SQLite skips the worker row-lock test. Run the PostgreSQL integration job before deployment.
In staging, run two or more worker processes against shared storage, PostgreSQL and Redis.
Measure queue age, completed jobs per minute, error rates, peak worker memory and the 95th
percentile request time under representative concurrent uploads and catalogue views.

## Production runbook

1. Create a staging PostgreSQL database and a dedicated Redis cache. Set DJANGO_SETTINGS_MODULE=config.production in the environment **before** starting Django. Supply the values shown in .env.example, including a randomly generated secret of at least 50 characters, explicit hostnames and an OpenAI key. PostgreSQL defaults to verify-full. Configure the CA and use authenticated Redis over TLS.
2. Back up the database and private files together. Restore into staging and verify record counts and sample documents before switching a populated site. Switching settings does not transfer SQLite data. Email uniqueness remains application-level. Check existing email duplicates before relying on email as an identifier.
3. Run `python manage.py check --deploy`, `python manage.py migrate` and `python manage.py collectstatic --noinput` against the intended environment. Serve only staticfiles publicly. Mount data/private_media privately on both web and worker instances.
4. Serve config.wsgi with a production WSGI server. The HTTPS endpoint must pass an accurate scheme and client REMOTE_ADDR. At a reverse proxy, overwrite untrusted headers and ensure the server receives the real scheme and client address. Set an upload body limit allowing for multipart overhead, request timeouts and CPU and memory limits. Confirm HTTP redirects once and HTTPS login succeeds.
5. Supervise `python manage.py process_handouts` separately. Each worker processes one job at a time. Monitor queue age, failed jobs and API spending. Between jobs, each worker checks for abandoned jobs at most once per minute and marks up to 25 failed after an hour without a heartbeat. Restart unhealthy workers. Re-upload the same handout or retry from the outline page. Retrying can incur additional provider charges.
6. Before release, run the integration workflow, check concurrent imports and role isolation, confirm backups can be restored, and test a rollback. Stop workers before rolling back. Restore the prior application configuration and its matching database and private file snapshot if necessary.

### Operational limits

The defaults allow 20 login submissions per IP per five minutes across admin and regular login, 10 registration submissions per IP per hour, and 10 upload attempts per authenticated teacher per UTC day. These are fixed windows and include failed submissions. Tune for shared campus addresses. The development cache is process-local. Production uses Redis.

Default limits per PDF are 25 MiB, 600 pages, 300,000 extracted characters and 10 model requests with up to 6,000 output tokens each. There are no automatic provider retries. These caps do not guarantee a dollar budget. Set independent billing alerts. Only use material authorized for third-party processing. Generated records start unverified. Approval marks the linked lectures and their topics verified and records the reviewer. Future student content queries must explicitly require verified material.

### Deployment warnings

HSTS starts at 300 seconds. W005 and W021 remain intentional while subdomain HTTPS coverage and domain ownership are unverified. Only configure DJANGO_HSTS_SUBDOMAINS=true after verifying every subdomain. Treat DJANGO_HSTS_PRELOAD=true as a separate domain decision after meeting preload requirements. Neither option is necessary for local development.
