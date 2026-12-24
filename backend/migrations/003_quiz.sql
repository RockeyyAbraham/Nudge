CREATE TABLE nudge.quizzes (
    user_id uuid REFERENCES auth.users(id) ON DELETE CASCADE,
    id uuid NOT NULL, started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    submitted_at timestamptz, state jsonb NOT NULL,
    PRIMARY KEY (user_id,id)
);
CREATE TABLE nudge.saved_questions (
    user_id uuid, question_id uuid, quiz_id uuid NOT NULL,
    saved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(user_id,question_id),
    FOREIGN KEY(user_id,quiz_id) REFERENCES nudge.quizzes ON DELETE CASCADE
);
CREATE TABLE nudge.quiz_requests (
    user_id uuid REFERENCES auth.users(id) ON DELETE CASCADE,
    key text, fingerprint text NOT NULL, response jsonb NOT NULL,
    PRIMARY KEY(user_id,key)
);
CREATE TABLE nudge.quiz_attempts (
    user_id uuid, quiz_id uuid, question_id uuid, topic_id uuid NOT NULL,
    outcome text CHECK (outcome IN ('correct','incorrect','unanswered')),
    difficulty text NOT NULL, mode text NOT NULL, hint_used boolean NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(user_id,quiz_id,question_id),
    FOREIGN KEY(user_id,quiz_id) REFERENCES nudge.quizzes ON DELETE CASCADE
);
ALTER TABLE nudge.quizzes ENABLE ROW LEVEL SECURITY;
ALTER TABLE nudge.saved_questions ENABLE ROW LEVEL SECURITY;
ALTER TABLE nudge.quiz_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE nudge.quiz_attempts ENABLE ROW LEVEL SECURITY;
