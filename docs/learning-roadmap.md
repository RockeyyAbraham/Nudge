# Nudge — Semester Learning Roadmap

Why this project exists and how to build it without it turning into "just called an API four times." Written for a tier-3 college placement portfolio — the bar is: can you defend every piece of this under interview questioning.

Companion doc: `docs/agent-architecture.md` (exact tech split per agent). See also `docs/teammate-and-training-notes.md` for hardware constraints and the teammate question.

## Ground rules for how this gets built

Split every piece of work into one of two modes:

- **Explain-then-drive** — for LangChain (structured output, tool-calling agents), RAG (retrieval pipeline), DBMS (schema design, RLS, aggregation queries), and transformer fine-tuning. These are the stated learning targets. Concept and design get explained first, you write the code, then it gets reviewed/corrected.
- **Vibe-code, then walk through it** — for Flask routes, CRUD boilerplate, dashboard/UI wiring. Not a learning target, but never a black box — always trace it after it's written. Same approach that worked on the "SmartPet hybrid RAG" project.

Classify each new piece of work against this list before starting it, don't re-decide every time.

## Timeline: one semester (3-4 months), one agent-cluster per month

### Month 1 — Planning Agent
**Learning target: DBMS (schema design, FKs, RLS) + LangChain structured output.**

1. Design the schema by hand: `subjects`, `topics`, `exams`, `study_plans`, `plan_tasks` — mirror the style of `backend/routes/create_profile_trigger.sql`. This is where DBMS is actually learned: foreign keys, an index on `(student_id, scheduled_date)`, Supabase RLS so a student only reads their own rows.
2. Structured output from Gemini: use LangChain's `with_structured_output` (Pydantic model for the roadmap) instead of manual `json.loads` + markdown-stripping — replaces the fragile parsing seen in the old `workflows/PlannerStage1.json` prototype. Good lesson in why structured output exists.
3. Wire into Flask: `backend/routes/planner.py`, reusing `_get_user_from_bearer` / `_service_supabase` / `_json_error` from `auth.py`. Endpoints: `POST /api/planner/generate`, `GET /api/planner/today`. Vibe-code this part — it's CRUD, not new concept.
4. Verify: run `python backend/nudge.py`, hit `/api/planner/generate` with a real payload + bearer token, confirm rows land in Supabase, confirm `/api/planner/today` filters correctly.

### Month 2 — Progress Agent + first transformer pass
**Learning target: DBMS (aggregation/joins) + real transformer fine-tuning.**

1. Add `quiz_attempts` (student_id, topic_id, score, timestamp); seed synthetic data before Quiz exists for real.
2. `get_progress_summary()` and `get_quiz_performance()` as LangChain tools, same pattern as `docs/v1plan.md`'s `get_today_plan` example. The SQL aggregation (`GROUP BY topic`, completion %) is the DBMS lesson here.
3. **Transformer, scoped small (see `docs/teammate-and-training-notes.md` for the full "is it worth it" reasoning):** write the heuristic baseline first (e.g. `score < 60% on last 2 attempts -> at risk`). Then fine-tune a small DistilBERT on Kaggle's free GPU to predict topic mastery from quiz data, and only keep it if it beats the baseline. `get_progress_summary()` calls whichever wins.
4. Verify: call the tools directly against seeded data in a Python shell, cross-check numbers against manual SQL queries.

### Month 3 — Learning Agent (RAG) + Coaching Agent (orchestrator)
**Learning target: RAG end-to-end + multi-tool agent orchestration.**

1. Port the *idea* of `workflows/PlannerStage1.json` into real Python/LangChain, not n8n: PDF upload → chunk → Gemini embeddings → Supabase pgvector (a real table, not `pet_profiles`) → `search_notes(query)` tool.
2. Build the Coaching Agent with `create_tool_calling_agent` + `AgentExecutor`, wired to all tools from the other three agents. Hardest agent to get right — tool selection, staying grounded, not hallucinating past the retrieved data.
3. Verify: reproduce the README's own test case — ask "Am I ready for DBMS?" and confirm the answer is grounded in the actual `get_progress_summary` / `get_quiz_performance` / `get_exam_schedule` values, not generic advice.

### Month 4 — Quiz, real Dashboard, polish, demo

1. Quiz generation reusing the Learning Agent's retriever + Progress Agent's weak-area data.
2. Wire the real dashboard (`templates/dashboard.html` is currently a static mockup with no backend calls) and the four new agent pages (`planner.html`, `progress.html`, `learn.html`, `coach.html` — also currently static mockups) to the real endpoints built in the months above.
3. Edge cases, README rewrite reflecting what's actually built, demo recording.

## What you walk away having learned

- **LangChain**: structured output generation, `@tool` functions, `create_tool_calling_agent` + `AgentExecutor` multi-tool orchestration.
- **RAG**: the full pipeline — chunking, embeddings, vector storage (pgvector), similarity search, grounding a generation in retrieved context.
- **DBMS**: schema design and normalization, foreign keys, Row Level Security, aggregation queries, and vector indexes as a category distinct from normal indexes.
- **Transformer training**: tokenizers, the HuggingFace `Trainer` API, train/eval split, and — just as importantly — how to justify reaching for a trained model over a heuristic with an actual comparison.

Immediate next step: Month 1, step 1 — design the Planner schema by hand, reviewed before it's applied to Supabase.
