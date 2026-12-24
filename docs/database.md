# Nudge PostgreSQL setup

Install backend/requirements-db.txt in the existing Flask environment. Keep DATABASE_URL in backend/.env with a percent-encoded password for the same project as SUPABASE_URL. Never commit this file. The migration role needs schema creation and access to auth.users. Enable vector in extensions before running migrations. The backend uses SSL and an unexposed nudge schema. A privileged connection bypasses RLS. Flask verifies bearer identity and scopes queries by that identity. Use a separate limited application role before broader deployment.

Run commands from the repository root with the backend virtual environment activated.

1. Stop Planner writes. Run `python backend/migrate.py --copy-planner` once for SQLite installations. It creates a timestamped backup in backend/instance and verifies each copied row in the same PostgreSQL transaction. Conflicting rows abort the copy. Use `python backend/migrate.py` for fresh installations or later schema updates. Add new numbered SQL files rather than changing applied ones.
2. Set NUDGE_PLANNER_DATABASE=postgres in backend/.env and restart Flask. Without that setting the Planner uses local SQLite. Never switch back after new writes without reconciling the latest changes. Quiz always uses PostgreSQL.
3. With SUPABASE_SERVICE_ROLE_KEY set, run `python backend/import_notes.py` for the local backend/instance/ktuspecial/pages.jsonl and corresponding set1 PDFs. Keep the bucket private. The current importer expects one document per course, scheme and module. Replacing a source requires a new migration or reindexing workflow.
4. With GEMINI_API_KEY and NUDGE_GEMINI_MODEL set, run `python backend/learning.py`. This sends filtered course text to Gemini. Completed batches are committed individually. Rerun after rate limits. Retrieval embeds syllabus labels and filters pages by course, scheme, module and embedding model. Topic relevance and answer correctness still need human evaluation. OCR filtering is heuristic.
5. Start the Flask application. Current coverage is KTU CSE 2024 semester 5 ML and the AI elective. Quiz capabilities derive available modules from the index. The Progress evidence table records individual outcomes, not mastery estimates.

Run `python -m unittest discover -s planner/tests` and `python -m unittest test_auth_session test_quiz` from backend. Run `node --test tests/quiz-contract.test.mjs` from the root.
