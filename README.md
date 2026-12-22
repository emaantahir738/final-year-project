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
| Vector Search | FAISS |
| Keyword Search | BM25 |
| Generative AI | OpenAI GPT-4.1 mini |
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

PR 04 implements student registration, session login and logout, separate Student and Teacher dashboards, profile editing, password changes, and administrator account management. The learning modules listed above are planned; dashboard placeholders do not link to unfinished features. The technology stack table is a roadmap, not a list of prerequisites.

## Run locally (Windows Git Bash)

Use Python 3.12 (verified with 3.12.1), Git, and a terminal. SQLite is included with Python. From the repository root:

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
python manage.py runserver
```

Open <https://127.0.0.1:8000/> or <https://localhost:8000/>. The development server creates a self-signed certificate under `~/.study-assistant/tls` on first use. Browsers may warn until you trust the local certificate. Keep `localhost.key` private. Only the public `localhost.crt` is for trust configuration. The certificate renews after about a year and may require renewed trust. The server accepts HTTPS only. Production uses its own TLS endpoint.

Bootstrap is bundled locally. No frontend build or network connection is needed to use the installed application.

Settings load the local `.env`; process environment variables take precedence. Set `DJANGO_SECRET_KEY` to a private generated value, `DJANGO_DEBUG` to `True` or `False`, and `DJANGO_ALLOWED_HOSTS` to comma-separated hostnames (no scheme or port). The example secret is intentionally rejected. Keep the real environment file, database, and virtual environment out of Git.

## Accounts and roles

- **Students** register publicly. Their dashboard and profile become available after login.
- **Teachers** are provisioned by a local operator or a superuser. Teachers have a separate dashboard, with no staff or administrator privileges by default.
- **Administrators** manage users in Django Admin. Use **Users** to add users, set passwords, or toggle **Active**. Select **Teacher** in the inline profile when adding a teacher, or assign/correct a role under **User profiles**. A superuser needs an explicit application role to open its corresponding dashboard.
- All active users may edit only their own first name, last name, and email, or change their password by supplying their current password. Existing users without a profile are not granted privileges: ordinary users land on their own profile, unprofiled superusers land in Admin. Wrong-role dashboard requests return 403.

In an activated environment, run:

```bash
python manage.py create_superuser --username mumtaz_admin --first-name Muhammad --last-name Mumtaz --email admin@example.org
python manage.py create_student --username mumtaz_student --first-name Muhammad --last-name Mumtaz --email student@example.org
python manage.py create_teacher --username mumtaz_teacher --first-name Muhammad --last-name Mumtaz --email tutor@example.org
```

All three commands accept the same optional flags. Django's built-in `createsuperuser` remains available. Use a secure interactive terminal for the password prompts. Sign in to <https://127.0.0.1:8000/admin/> as the superuser. No default accounts or passwords are installed.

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

Authentication uses Django sessions, hashed passwords, configured password validators, CSRF-protected forms, POST-only logout, and local redirect validation. Successful and failed sign-ins, logout, and command-based account creation generate events without passwords, submitted credentials, or session tokens. Registration, command-based provisioning, and profile edits check email availability case-insensitively at the application level; Django's built-in user table does **not** enforce unique email. Existing and admin-managed data may contain duplicates.

Local development uses HTTPS and SQLite. See [release checks and deployment instructions](HARDENING.md) for the production settings, shared rate limits, and worker. MFA, email verification and password recovery remain future work.

## Disclaimer

The system is intended to support academic learning and examination preparation. Past-paper analysis provides guidance based on historical patterns and does not predict or guarantee future examination questions.
## Course Material Management

Run `python manage.py migrate` after updating. Open **Teacher Dashboard â†’ Course Material Management** to search, filter, upload, preview and download private PDFs. The **Course materials** shortcut on a course preselects that course. Teachers manage their own courses and superusers can manage all courses.

Library uploads are storage-only. For AI extraction, use **Upload handout** on the course page instead. Both workflows share the same private storage, validation, daily upload allowance and per-course SHA-256 duplicate check. Renaming or archiving a file does not make it eligible for another upload to the same course.

Open **View** to archive a material. Restore returns it to its earlier status. Permanent deletion requires archival and explicit confirmation. Active processing jobs and protected mapping history prevent deletion. The PDF is removed after database commit, while existing lectures and topics remain. Keep `data/private_media` outside publicly served directories.

Choosing **Delete** on the course list permanently removes the entire course, including
its outlines, handouts, presentations, archived materials, processing history, lectures
and topics. Uploaded files are removed after the database commits unless another material
still uses them. Archiving a course keeps its data.

## PowerPoint lecture content

Use **Add slides** on a lecture to preselect the course and lecture number. From **Course
materials → Upload PowerPoint**, select the course and enter a lecture number or leave it
blank for a file named `Lecture 5.ppt` or `Lec05.pptx`. Creating a missing lecture requires
confirmation and a title.

The upload accepts PowerPoint 97–2003 (`.ppt`) and `.pptx` files up to 25 MB. Extracted
slide text appears under the lecture overview in slide order. Each presentation stays
separate from existing notes and topics. Archiving or deleting the presentation removes
its slide section from the lecture. Images are not transcribed. Uploads use local extraction.

## Course outline PDFs

Open **Course Management > Outline** to view the course's outline PDFs or upload one.
Alternatively, choose **Course Material Management > Upload material > Outline** and select a PDF.
The file is stored privately with the same validation, duplicate checks and access rules as other materials.
Uploading a searchable outline with a numbered lecture table creates basic lectures, reading
references and study prompts locally for review. Numbering must start at 1 and be continuous.
A declared lecture count must match. Matching numbered lectures are left intact, and a conflicting
title stops the import without partially changing the course. Other PDFs remain in the library.

For AI notes, choose **Upload and generate with OpenAI** or select **Create Content from Outline**
on the uploaded PDF, outline list or local review page before approving. This sends the course
title and extracted outline text to OpenAI. Generated overviews and explanations replace unchanged
local placeholders. Teacher edits are preserved. A failed request keeps the local review available
for retry. After successful generation, review the notes before generating again. This requires
`OPENAI_API_KEY` and uses the same worker as handouts when queuing is enabled.
After a successful run with no unreadable pages, the app saves the generated draft with the job.
Repeat runs reuse it without another OpenAI call when the PDF, course title, model, prompt and
processing version match. Runs without a matching draft can incur charges.

For numbered outlines, each set of notes is keyed by lecture number. Titles and order come from
the PDF. Incomplete groups are retried in smaller groups within the configured batch limit.
Only a complete draft is saved. Other lectures are matched by normalized title within the course and topics by normalized title within
each lecture. Capitalization, Unicode normalization and whitespace differences are ignored. Renamed
or paraphrased titles can still appear as new items. Approved descriptions are preserved. If multiple
lectures match, resolve the ambiguous titles before retrying. Review the linked additions, including
any examples inferred from headings, tick the review checkbox and select **Approve outline content**. Approval applies only
to that run's additions. Existing structured draft history remains available from the source material.

## Handout import

Install requirements, set `OPENAI_API_KEY` in the server's local `.env`, and restart Django.
Handout generation uses only OpenAI's `gpt-5.4-mini`, with no fallback provider or model.

In an active course, choose **Upload handout** and **Generate lectures and topics**.
Use a searchable PDF or English scan (25 MB, 600 pages maximum).
Pages without embedded text use local English OCR. Check the review screen for
skipped pages and verify OCR accuracy. Scans can take longer to process.
Only upload material you can share with OpenAI: extracted text is sent in batches
and API usage is billed. Local generation runs during the request by default. To queue locally, set
`HANDOUT_QUEUE=true` and run `python manage.py process_handouts` in a second terminal.
Production always queues generation. Refresh the course to see its status.
The original PDF is saved privately on success. Review the appended lectures and
topics before choosing **Approve reviewed handout**. Upload the same file again
to retry a failed queued job. Successful imports cannot be duplicated.
