# Nudge — Transformer Training Scope & Teammate Notes

Two decisions that shape the Month 2 / Progress Agent work and the overall pace of the project. Companion docs: `docs/agent-architecture.md`, `docs/learning-roadmap.md`.

## Hardware: no local training, ever

No gaming laptop / capable local GPU is available for this project. Do not train anything locally — that's how a laptop gets fried under sustained GPU load it wasn't built for.

Use free cloud compute instead:
- **Kaggle Notebooks** (preferred) — free T4/P100 GPU, ~30 GPU-hours/week, zero setup cost to the local machine, runs in the cloud while the laptop does nothing.
- **Google Colab free tier** — fallback if Kaggle's queue is busy.

This is not a compromise. DistilBERT-sized fine-tuning (66M params) on a few thousand rows finishes in minutes to an hour on a free Kaggle T4. This project is fine-tuning a small pretrained model on real data, not training a large model from scratch — a completely different weight class from what a gaming laptop would even be needed for.

## Is the transformer piece worth building at all

Yes, but only inside a scoped bar — otherwise cut it. The bar:

1. **Keep the model small on purpose.** DistilBERT or similar, fine-tuned on quiz-attempt data to predict something concrete: "is this topic actually mastered, or at-risk" from a student's quiz response pattern. Small model, real task, real (even partly synthetic) data.
2. **Build the heuristic baseline first.** Before touching a transformer: `score < 60% on last 2 attempts -> at risk`. Train the model second, and only keep it in the system if it beats the heuristic. "I built a heuristic, then trained a model and it improved accuracy by X%" is a stronger interview answer than "I trained a transformer" on its own — it proves the reach for a model was justified, not reflexive.
3. **Bound the time.** This is a 1-2 week side-quest inside Month 2 of `docs/learning-roadmap.md`, not a research project. If it's eating a month, or there isn't enough signal in the data to train on, that's the signal to cut it. A working 4-agent system with a documented "evaluated a transformer here, heuristic won on the data available" is still a strong, mature interview line — arguably stronger than forcing a model in where it doesn't pull its weight.

Decision as of 2026-09: build it, integrated into the real Progress Agent pipeline (not a side-project on a toy dataset), scoped and timeboxed as above.

## Bringing in a teammate

Feasible, but be deliberate about the split given *why* this project exists: to walk out with hands-on LangChain / RAG / DBMS / transformer-training experience that stands up in a placement interview. If a teammate takes over the Learning Agent's RAG pipeline or the transformer fine-tune, that piece can no longer be credibly claimed as personal work in an interview.

**Recommended split:**
- **Keep personally:** schema design, the RAG pipeline (Learning Agent), the Coach's tool-calling orchestration, the transformer fine-tune — the four learning-target pieces from `docs/learning-roadmap.md`.
- **Good for a teammate:** wiring the real dashboard and the four agent-page mockups (`templates/planner.html`, `progress.html`, `learn.html`, `coach.html`) to the live APIs, the Quiz UI/feature, deployment, and Progress Agent plumbing once the schema is already designed.

This way the project ships faster without diluting the interview story: "I designed and built the core agent architecture" stays true regardless of who wired up the buttons.
