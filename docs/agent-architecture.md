# Nudge — 4-Agent Architecture & Tech Stack Split

Reference doc. Written so work can resume from this file alone if the chat history behind it is gone.

## Current repo state (verified, not aspirational)

Phase 1 (Foundation) is done: Supabase auth (email/OTP + Google OAuth), profile completion, a DB trigger syncing `auth.users` → `profiles` (`backend/routes/create_profile_trigger.sql`), Flask backend (`backend/nudge.py`, `backend/routes/auth.py`), and a Flask-served static frontend (`templates/*.html`, Tailwind CDN + the "vivid" theme in `templates/assets/vivid/`).

None of the 4 agents below exist in backend code yet. `workflows/PlannerStage1.json` is a disconnected n8n prototype (PDF → Gemini extraction → Supabase vector store) — useful only as a reference for the ingestion prompt shape, not something to keep depending on (it still points at a leftover `pet_profiles` table from a prior project). `docs/v1plan.md` is an older Telegram-bot-first version of this plan; superseded by the Flask architecture below, but its LangChain code snippets are still the right reference pattern.

Four new UI mockups now exist for reference: `templates/planner.html`, `templates/progress.html`, `templates/learn.html`, `templates/coach.html` — static, matching the existing `dashboard.html`/`profile.html` visual system exactly (same Tailwind config, same `vivid-card`/`vivid-btn`/`vivid-input` classes from `templates/assets/vivid/theme.css`, same navbar shell). They render mock data only; no backend calls yet.

---

## The 4 agents, and exactly what tech touches each one

| | **Planning Agent** | **Progress Agent** | **Learning Agent** | **Coaching Agent** |
|---|---|---|---|---|
| **Owns tables (Supabase Postgres)** | `subjects`, `topics`, `exams`, `study_plans`, `plan_tasks` | `quiz_attempts` (reads `topics`/`exams`) | pgvector embeddings table (chunked notes) | none — no storage of its own |
| **LLM use** | Gemini, **structured output** (Pydantic schema → JSON roadmap, via LangChain's `with_structured_output`) | Gemini optional, only to phrase a summary sentence — the actual mastery/at-risk call comes from the fine-tuned model | Gemini for **embeddings** (ingestion) + generation (summaries/flashcards) | Gemini, **tool-calling agent** mode — decides which tools to call, synthesizes the final answer |
| **Special tech** | none beyond structured-output prompting | a small **fine-tuned DistilBERT** classifier (trained on Kaggle, loaded for inference) — the only agent touching HuggingFace/`transformers` | **pgvector + retriever** — chunk → embed → similarity search, the RAG pipeline | LangChain **`create_tool_calling_agent` + `AgentExecutor`** — no new tech, pure orchestration over the other three agents' tools |
| **Exposes to Coach** | `get_today_plan()`, `get_exam_schedule()` | `get_progress_summary()`, `get_quiz_performance()` | `search_notes(query)` | nothing — it's the consumer |
| **Flask blueprint** | `backend/routes/planner.py` | `backend/routes/progress.py` | `backend/routes/learning.py` | `backend/routes/coach.py` |
| **Frontend mockup** | `templates/planner.html` | `templates/progress.html` | `templates/learn.html` | `templates/coach.html` |
| **DBMS concept it teaches** | schema design, foreign keys, Row Level Security | aggregation/`GROUP BY`, joins | vector indexing (pgvector — different from a normal B-tree index) | none — it's the one agent with no direct DB access |

### Runtime data flow

```
Student asks Coach a question
        |
        v
Coaching Agent (LangChain AgentExecutor)
        |
        +-- get_today_plan() / get_exam_schedule()  -->  Planning Agent's tables
        +-- get_progress_summary()                  -->  Progress Agent's tables + DistilBERT model
        +-- get_quiz_performance()                  -->  Progress Agent's tables
        +-- search_notes(query)                     -->  Learning Agent's pgvector store
        |
        v
Synthesizes one grounded answer
```

The three worker agents never call each other directly — each is just a Flask blueprint exposing tool functions against its own tables. The Coaching Agent is the only one that fans out to all three, which is why it's built last (Month 3 of the roadmap): it's useless until the others exist to call.

One nuance worth keeping precise: the transformer only lives inside Progress Agent's `get_progress_summary()` — it is not a fifth agent, it's a model that one specific tool calls for one specific sub-decision ("mastered vs. at-risk"). Everything else in the system is plain LangChain + Gemini, no custom model.

---

## Schema sketch (Planning + Progress Agent tables)

```sql
-- Planning Agent
subjects   (id, student_id, name)
topics     (id, subject_id fk, name, difficulty, exam_id fk nullable)
exams      (id, student_id, subject_id fk, exam_date)
study_plans(id, student_id, generated_at)
plan_tasks (id, plan_id fk, topic_id fk, scheduled_date, status)
  -- index on (student_id, scheduled_date) for the "today's plan" query

-- Progress Agent
quiz_attempts (id, student_id, topic_id fk, score, attempted_at)
```

Follow the existing trigger/RLS pattern from `backend/routes/create_profile_trigger.sql` for anything that needs an auto-created row, and Supabase Row Level Security so a student only ever reads their own rows across every one of these tables.

## Reuse — don't rebuild what already exists

- `backend/routes/auth.py`: `_get_user_from_bearer`, `_service_supabase`, `_json_error`, `_safe_error_message` — every new blueprint follows this exact auth/error shape.
- `docs/v1plan.md`: keep its `@tool` function and `AgentExecutor` code snippets as the reference pattern for the Coaching Agent.
- `templates/dashboard.html` / `templates/profile.html`: the shared visual system (colors, `vivid-card`, `vivid-btn`, navbar) — every new page copies this shell rather than inventing a new one.
