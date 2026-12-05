# Exam-Aware Study Assistant

An AI-powered web application designed to help students prepare for examinations using course materials, practice quizzes, past-paper analysis, and personalized study recommendations.

## Project Overview

The Exam-Aware Study Assistant helps students find answers within official course materials, practice teacher-approved MCQs, identify weak topics, and prioritize their exam preparation based on historical examination patterns.

This project is being developed as a BS Computer Science Final Year Project (FYP).

## Planned Features

- Course material and PDF management
- Retrieval-Augmented Generation (RAG) based question answering
- Answers with lecture and page references
- AI-generated MCQs with teacher approval
- Interactive quizzes and automated scoring
- Student performance tracking
- Weak-topic identification
- Past-paper analysis and topic prioritization
- Personalized study recommendations

## Technology Stack

| Category | Technology |
|---|---|
| Programming Language | Python |
| Backend | Django |
| Frontend | HTML, CSS, JavaScript, Bootstrap |
| Database | SQLite |
| PDF Processing | PyMuPDF, pdfplumber |
| Embeddings | Sentence Transformers |
| Vector Search | FAISS |
| Keyword Search | BM25 |
| Generative AI | LLM API |
| Containerization | Docker, Docker Compose |
| CI/CD | GitHub Actions |
| Version Control | Git, GitHub |

## System Architecture

The application follows a modular monolithic architecture, with clearly defined modules and responsibilities. The architecture prioritizes maintainability, security, scalability, testability, simplicity, and cost efficiency.

## Development Approach

Development follows an incremental, pull-request-based approach. The project is divided into 12 planned implementation tasks, each associated with a dedicated pull request.

Every pull request will include implementation, testing, documentation, and review before being merged into the main branch.

## Project Status

**Under Development**

PR 06 adds teacher course, lecture, topic, and CSV catalogue management; private PDF upload; persistent local handout extraction; teacher review and approval; and access to approved source excerpts. Embeddings, retrieval, question answering, quizzes, analytics, and past-paper analysis remain future features.

## Run locally (Windows Git Bash)

Use Python 3.12 or newer, Git, and a terminal. Python 3.13.0 was used for this implementation's verification. SQLite is included with Python. From the repository root:

```bash
# Only create the virtual environment if it does not already exist.
test -d .venv || py -3.12 -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements.txt
python -m pip check

# First run only: create .env with a fresh secret, without printing it.
# Exclusive creation prevents overwriting an existing configuration.
python -c "from pathlib import Path; import secrets; Path('.env').open('x').write(Path('.env.example').read_text().replace('replace-with-a-local-secret', secrets.token_urlsafe(64)))"

python manage.py migrate
python manage.py check
python manage.py runserver 127.0.0.1:8000
```

Open <http://127.0.0.1:8000/>. Bootstrap is bundled locally. No frontend build or network connection is needed to use the installed application.

Settings load the local `.env`; process environment variables take precedence. Set `DJANGO_SECRET_KEY` to a private generated value, `DJANGO_DEBUG` to `True` or `False`, and `DJANGO_ALLOWED_HOSTS` to comma-separated hostnames (no scheme or port). The example secret is intentionally rejected. Keep the real environment file, database, and virtual environment out of Git.

## Accounts and roles

- **Students** register publicly. Their dashboard and profile become available after login.
- **Teachers** are provisioned by a local operator or a superuser. Teachers have a separate dashboard, with no staff or administrator privileges by default.
- **Administrators** manage users in Django Admin. Use **Users** to add users, set passwords, or toggle **Active**. Select **Teacher** in the inline profile when adding a teacher, or assign/correct a role under **User profiles**. A superuser needs an explicit application role to open its corresponding dashboard.
- All active users may edit only their own first name, last name, and email, or change their password by supplying their current password. Existing users without a profile are not granted privileges: ordinary users land on their own profile, unprofiled superusers land in Admin. Wrong-role dashboard requests return 403.

In an activated environment, run:

```bash
python manage.py createsuperuser
python manage.py create_teacher
# Or provide only the non-sensitive fields; the password is still prompted:
python manage.py create_teacher --username tutor --first-name Alex --last-name Lee --email tutor@example.org
```

Use a secure interactive terminal for the password prompts. Sign in to <http://127.0.0.1:8000/admin/> as the superuser. No default accounts or passwords are installed.

## Course catalogue and documents

Teachers can create courses, activate one course at a time, manage lectures and topics, and import a CSV catalogue. A synthetic example is available at [static/samples/catalogue-example.csv](static/samples/catalogue-example.csv). The required headers are `lecture_number,lecture_title,topic_name,topic_slug,keywords`; separate keywords with semicolons. Imports validate all rows before making changes and reject conflicting existing metadata.

Teachers can upload handouts or past-paper PDFs. Uploads are limited by `MAX_UPLOAD_MB` (default 25 MB) and `MAX_PDF_PAGES` (default 600), must be readable, unencrypted PDFs, and are stored under the private `DATA_DIR/uploads` directory using server-generated filenames. The original filenames are display metadata only. Past papers are retained but are not parsed. Do not place the SQLite database or runtime directory on a network or synchronized filesystem.

Handout processing is asynchronous. After a teacher queues extraction in the document page, start the worker in another terminal using the same environment and database:

```bash
source .venv/Scripts/activate
python manage.py run_worker
```

`python manage.py run_worker --once` processes at most one available job. A cross-platform OS file lock prevents a second worker from running concurrently; interrupted stale jobs are recovered after the configured `JOB_STALE_SECONDS` (default 900). Jobs retry transient errors up to `JOB_MAX_ATTEMPTS` (default 3). The lock file is in `DATA_DIR` and is not a permanent lock if the worker exits.

Successful extraction creates page-numbered segments in **Needs review** state. Teachers must correct mappings as needed and verify or exclude each segment before approving a document as **Ready**. Students can browse the active catalogue and access only approved, verified, non-excluded handout excerpts. Unreviewed material, past papers, and retired documents are unavailable to students.

Set `DATA_DIR`, `MAX_UPLOAD_MB`, `MAX_PDF_PAGES`, `JOB_MAX_ATTEMPTS`, and `JOB_STALE_SECONDS` in `.env` as needed. Numeric values must be positive integers. Migrate the database after updating the project:

```bash
python manage.py migrate
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

Text extraction uses PyMuPDF with pdfplumber as a fallback. It cannot reliably interpret scanned pages, complex tables, diagrams, or all code formatting; OCR is intentionally not included. Extraction suggestions are not trusted as verified academic content. SQLite WAL improves local reader/writer concurrency but SQLite still serializes writes and is not a high-availability database. Embeddings, FAISS/BM25, RAG, MCQ generation, and past-paper question extraction are out of scope.

## Verification

```bash
python -m pip check
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
git diff --check
```

Tests use a separate database and cover validation, atomic provisioning, session and role boundaries, admin permissions, CSRF, profile isolation, and password changes.

## Security boundaries

Authentication uses Django sessions, hashed passwords, configured password validators, CSRF-protected forms, POST-only logout, and local redirect validation. Successful and failed sign-ins, logout, and command-based teacher creation generate events without passwords, submitted credentials, or session tokens. Registration, teacher provisioning, and profile edits check email availability case-insensitively at the application level; Django's built-in user table does **not** enforce unique email. Existing and admin-managed data may contain duplicates.

This configuration targets localhost HTTP. Before hosting, disable debug, configure HTTPS and Secure session/CSRF cookies, and set deployment-specific secrets and allowed hosts. Rate limiting, MFA, email verification, and password recovery are deferred. No Docker, CI, or cloud services are needed for this PR.

## Disclaimer

The system is intended to support academic learning and examination preparation. Past-paper analysis provides guidance based on historical patterns and does not predict or guarantee future examination questions.
