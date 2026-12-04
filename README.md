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
- Student and teacher dashboards
- Role-based access control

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

The project is currently in its initial development phase. Features will be implemented incrementally according to the implementation specification.

## Disclaimer

The system is intended to support academic learning and examination preparation. Past-paper analysis provides guidance based on historical patterns and does not predict or guarantee future examination questions.