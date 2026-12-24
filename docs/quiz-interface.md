# Quiz workspace and service boundary

Open `/quiz.html`. The client uses `NudgeSession.fetch` for same-origin requests. It keeps no local answer keys, history, scores or bookmarks. The shared profile currently selects a semester within KTU 2024 CSE. There are no independently stored branch or scheme fields yet.

## Available today

- `GET /api/auth/me` supplies the signed-in profile.
- `GET /api/planner/electives/{semester}` supplies the student's confirmed electives. The selector combines those with the required courses in `profile-curriculum.js`.
- `GET /api/planner/syllabus/{code}?include=topics` returns a title and modules containing number, pages and topics. Each topic has an opaque UUID and its original name. Calling without the parameter preserves the original response. Unsupported courses return an empty module list.
- Use `planner.syllabus.syllabus_summary(code, include_topics=True)` in Python to resolve IDs. IDs are stable for the same curriculum, course, module and exact name. Renaming or moving a topic needs an explicit mapping for historical results. Store the original labels with each attempt.

## Quiz API v1

All remaining paths are relative to `/api/quiz`. A missing capabilities route leaves syllabus browsing available and disables generation. The sole browser adapter is `templates/js/quiz/api.js`. Never put provider credentials in the browser.

| Method and path | Input | JSON response |
| --- | --- | --- |
| GET /capabilities | None | `{version:1, configurations:[{subject_id,mode,count,difficulty}], features:[...]}` |
| POST /attempts | `{subject_id,topic_ids,mode,count,difficulty}`, or `{retry_id}`, or `{saved_ids}` | New active attempt |
| GET /attempts | None | `{attempts:[{id,subject,started_at,mode,status}]}`, most recent first, ISO timestamp |
| GET /attempts/{id} | None | Active or submitted attempt |
| POST /attempts/{id}/answer | version, question_id, answer_id | Updated attempt |
| POST /attempts/{id}/flag | version, question_id, flagged | Updated attempt |
| GET /attempts/{id}/hints/{question_id} | Practice only | `{hint}` |
| POST /attempts/{id}/check | version, question_id | Updated attempt with locked feedback for that practice question |
| POST /attempts/{id}/submit | version | Submitted attempt with complete review and results |
| GET /saved | None | `{questions:[...]}` with subject_id, subject and can_practise added to each question |
| PUT or DELETE /saved/{question_id} | Empty object | `{saved:boolean}` |


The capabilities response also includes modules keyed by subject code. Generation currently supports text MCQs. Diagram media is reserved for future use. See [database setup](database.md). Subject IDs are course codes. Modes are practice and mock, counts are 5, 10, 20 and 30, and difficulties are mixed, easy, medium and hard. Optional features are history, resume (requires history), hints, retry, bank and saved_practice (requires bank). Saved practice takes up to 30 eligible question IDs in bank order and reuses those IDs. Practice retries reuse questions. Mock retries generate fresh questions within the attempted topics.

## Representations

- Attempt fields are id, version (monotonically increasing integer), subject_id, subject, mode, difficulty, status (active or submitted), elapsed_seconds, questions and, after submission, result. The server owns elapsed time. Return a complete refreshed attempt on each edit.
- Questions have id, module (positive integer), topic_id, topic, prompt, options (two or more distinct id/text pairs), answer_id (nullable), flagged and saved. IDs are nonempty strings of letters, digits, underscores and hyphens. Keep order and IDs stable across updates.
- Optional blocks support code with text, math with presentation MathML in mathml, table with rectangular string rows including the header, and diagram with media_id and alt. Do not send executable HTML.
- Feedback contains correct_id and explanation. Omit feedback until that question is checked in practice or the attempt is submitted. Never include hints, answer keys, correctness markers, explanations or revealing metadata in any other payload, including media and saved questions. Prevent access via saved practice or retry while the corresponding mock is open.
- Result fields are score_percent, correct, incorrect, unanswered and topics (one topic_id, correct and total per assessed topic). Calculate them on the server.
- Errors return a non-success status and a student-safe message. Use 401 for expired authentication and 409 for stale versions. Require idempotency for mutations keyed by authenticated student, route and Idempotency-Key. Enforce uniqueness of saved student/question pairs.

## Server responsibilities

Derive identity exclusively from the verified bearer token. Check ownership on every read and write including question IDs, media, hints, saved practice and retry. Validate enrollment and electives against the profile, then allow only the exact curriculum IDs for the requested course. The browser selection is untrusted.

Resolve notes through the Learning service with course, scheme, module and selected topic filters. Exclude unusable OCR. Keep source page references and verify question content against the retrieved evidence before returning it. Allocate one question per selected topic before repeating where possible. Return a clear error if there is insufficient grounded material.

On final submission, persist results once through the Progress-owned quiz_attempts boundary in [the architecture document](agent-architecture.md). Retain attempt ID, question ID, authenticated student, topic ID, observed outcome (including skipped), time, difficulty and practice/hint context. Deduplicate replays by attempt and question. Progress aggregates evidence across attempts. The browser never writes a mastery estimate, calls the model directly or changes the Planner.
