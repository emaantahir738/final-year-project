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
python manage.py create_superuser --username eman_admin --first-name Eman --last-name Tahir --email admin@example.org
python manage.py create_student --username eman_student --first-name Eman --last-name Tahir --email student@example.org
python manage.py create_teacher --username eman_teacher --first-name Eman --last-name Tahir --email tutor@example.org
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

In **Course Management**, select **Delete** to review the course name and the number of
lectures and materials. **Yes, delete course** permanently removes the course, enrollments,
lectures, topics, materials (including archived files), mapping history and processing jobs.
It also stops pending and running work. User accounts and files still referenced by another
course are preserved. **Cancel** returns to the course list without making changes.

Run `python manage.py migrate` after updating. Open **Teacher Dashboard â†’ Course Material Management** to search, filter, upload, preview and download private PDFs. The **Course materials** shortcut on a course preselects that course. Teachers manage their own courses and superusers can manage all courses.

**Past papers** are processed on upload when the course has lectures and an OpenAI API key is configured. Extracted exam text and the lecture and topic titles are sent to OpenAI. Only upload exams you have permission to share. Check the original questions, source pages, lecture matches, steps and answers before choosing **Approve solved examples**. Approved examples stay with the lectures when notes are edited or slides are merged. If you uploaded a paper before creating lectures, open the paper and select **Generate solved examples** afterward.

Past papers accept up to 50 MB by default (`PAST_PAPER_MAX_SIZE_MB`). Large scans can take several minutes. The app reads sideways single-question quiz tables, excludes the radio buttons, and reports unreadable pages for review. It removes common advertisements and answer labels locally. A separate OpenAI extraction pass selects course questions by their source lines. Only selected questions go to the solver and the exam-style MCQ generator. Extraction and solving both use API calls. Check OCR against the original PDF, especially short operators and similar-looking characters.

Each solution must match the exact source lines of a selected question and an existing lecture. If a match is missing or conflicting, the other questions continue to review. Teachers can see exclusions under **Questions left out**. Only matched examples supply questions for later MCQ generation. If no question passes, the paper stays saved and the course stays unchanged. Open the paper and choose **Generate solved examples** to retry.

CS exams can include addresses such as `0x22F224`, binary literals, operators, C++ expressions such as `ios::in`, and escape sequences such as `\0`. The English check applies to generated explanations and answers. It ignores technical notation during detection and preserves the original text for review.

Other library uploads stay private and do not automatically contact OpenAI. Use **Upload handout** on the course page for immediate generation or review the options below for stored material. Both workflows share private storage, validation, the daily upload allowance and a per-course SHA-256 duplicate check.

Uploading the same handout again, even under another name, reopens its saved copy or pending review. An archived handout is restored. Reopening a PDF does not use another upload allowance or start another job. The course form can process a library handout for the first time or retry a failed job using the stored file. A PDF saved as another material type keeps that type.

Open **View** to archive a material. Restore returns it to its earlier status. For finished
materials, archive before confirming permanent deletion. For queued or running work,
choose **Delete** and confirm **Stop processing and delete**. If the upload tab is waiting,
open Course Material Management in a second tab. Protected mapping history still prevents
deletion. A successful deletion removes the job and deletes the file after the database
commit. Existing lectures and topics remain.

Workers check for cancellation between OCR pages and every half second while waiting
for an AI response. A page already being scanned may finish. Cancelling the local
request cannot guarantee that a provider stops work or waives charges for text
already sent. Keep `data/private_media` outside publicly served directories.

## MCQs Management

Open **MCQs Management** on the teacher dashboard and choose an active course and lecture.
Use lecture notes and topics alone, or upload a **Past Paper** PDF for the same course
and select it to guide the difficulty and style of new questions. Both modes use the
lecture as the subject. Generation sends the lecture, existing question stems and any
selected exam text to OpenAI after confirmation. Set `OPENAI_API_KEY` on the server.
The daily request limit per teacher defaults to 60 (`MCQ_REQUESTS_PER_DAY`).

Each lecture holds up to 20 questions across both modes, including pending drafts.
Review the four options, correct answer and explanation. Use **Approve** for one
question or **Approve all** for all pending MCQs shown in the current lecture. Delete
unwanted questions to free space. The bank and answers are teacher-only.

Choosing **Delete** on the course list permanently removes the entire course, including
its outlines, handouts, presentations, archived materials, processing history, lectures
and topics. Uploaded files are removed after the database commits unless another material
still uses them. Archiving a course keeps its data.

## Enrollment Management

Teachers can use **Enrollment Management → Enroll students** to add students directly.
Choose **Enrollment settings** beside an active course to customize its unique course ID,
set a capacity, and enter or generate a join key of 8–128 characters. Copy the key before
saving, then privately share the case-insensitive course ID and key with your students.
Only the key's hash is saved. Leave the key blank to keep its current setting.

Each active enrollment uses one seat. Leave capacity blank for unlimited seats. A full
course blocks new enrollments and reactivations until a seat opens or the limit increases.
If a group exceeds the remaining seats, nobody in that group is added.

Students enter both values under **Enrollment → Join a course**. The key is case-sensitive.
Replacing or disabling it leaves existing enrollments intact. A student whose enrollment
was deactivated needs a teacher to reactivate it from **View roster**.

**Enrollment history** lists each course with its enrollment status and date.
Under **My Active Courses**, select **View Lectures** for the complete list of verified
lectures. Each lecture shows the lecture content followed by **Solved past exam questions**
when available. Use **Previous Lecture** and **Next Lecture** at the bottom or
**All Lectures** to return to the list. **Take Quizzes** opens practice once questions
are approved, and **Quizzes History** shows attempts for that course.

## Discussion Forum

Run `python manage.py migrate` to create the forum tables. Open **Discussion Forum**
from either dashboard and select a course. Students can ask questions in their
active courses. The teacher who owns the course and its enrolled students can
comment directly on each question. Teacher comments carry a **Teacher** badge.
Use **Edit** beside your own question or comment, then **Save changes** or
**Cancel**. Saved changes appear with an **Edited** label for everyone in the course.

Questions appear newest first, with comments in chronological order. The forum
does not support nested replies, tags or mentions. Teachers can read discussions
in their archived courses. Deleting a course also deletes its discussions.

## PowerPoint lecture content

Use **Add slides** on a lecture to preselect the course and lecture number. From **Course
Material Management → Upload Material**, choose **Lecture Slides** as the material
type. Select the course and enter a lecture number or leave it
blank for a file named `Lecture 5.ppt` or `Lec05.pptx`. Creating a missing lecture requires
confirmation and a title.

The upload accepts PowerPoint 97–2003 (`.ppt`) and `.pptx` files up to 25 MB. Extracted
slide text appears under the lecture overview in slide order. Each presentation stays
separate from existing notes and topics. Archiving or deleting the presentation removes
its slide section from the lecture. Images are not transcribed. Uploads use local extraction.

## Course outline PDFs

Open a course in **Course Management** and follow its outline link to view or upload outline PDFs.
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

Locally prepared numbered outlines are processed in groups of up to eight lectures.
Other recognized lecture tables are checked for completeness and processed in groups of up to six.
If the course already has a different structure, review the proposed lecture titles,
existing content matches and topic placements. **Approve outline and reorganize lectures**
applies the new order and merges overlapping entries. **Discard plan** keeps the current
course unchanged. Changes to lecture or topic content during review require a fresh plan.
If the lecture list already matches, new teaching material is integrated into drafts of
the affected lectures.

## Improving existing lectures

Choose **Add slides** on a lecture, then **Upload and merge into lecture**.
For a saved presentation, open it and choose **Merge into lecture**. This sends the
selected lecture's notes, topic explanations and extracted slide text to OpenAI.
Review the draft and compare it with the previous notes. **Approve merged lecture**
replaces only that lecture's description, preserving the topic records and source deck.
If someone edits the source notes during review, discard the draft and merge again.
**Upload only** stores the presentation without an AI request.

Once the course has any lectures, including manually entered or handout-generated ones, use **Improve existing lectures**
on the course handout form or open a stored PDF or presentation and select the same action.
The app sends extracted text and the full numbered catalogue of lecture and topic titles to
OpenAI. Leave a presentation's lecture number blank for automatic selection or specify a
preferred lecture. Slides can also match other lectures. The review covers the whole course,
including lectures on other pages. If a generated section lacks a unique lecture match,
the app compares each topic with existing titles and notes locally using TF-IDF cosine
similarity. Review the proposed destinations before approval. Inspect the original
document for missing details and check any unreadable pages or slides reported by the app.

The app groups all matched material by lecture. For each affected lecture, it sends
the current notes, topic explanations and matched material to OpenAI for a single
revised draft. Each revision can incur additional API charges. Review the drafts on
the course page. **Approve merged lectures** replaces the notes together and keeps
the original uploads and topics under **Lecture sources**. Editing a source topic
makes its new text visible again. If notes or topics changed during review, discard
the suggestions and generate fresh drafts. **Discard suggestions** keeps the upload
without changing lectures. To expand the catalogue, add a lecture manually or import
a revised outline.

## Handout import into an empty course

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
