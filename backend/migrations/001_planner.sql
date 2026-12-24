CREATE TABLE nudge.study_plans (
    user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    document text NOT NULL CHECK (jsonb_typeof(document::jsonb) = 'object')
);
CREATE TABLE nudge.profile_electives (
    user_id uuid REFERENCES auth.users(id) ON DELETE CASCADE,
    semester integer CHECK (semester BETWEEN 1 AND 8),
    selections text NOT NULL CHECK (jsonb_typeof(selections::jsonb) = 'object'),
    PRIMARY KEY (user_id, semester)
);
CREATE TABLE nudge.planner_proposals (
    user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    token text NOT NULL, version integer NOT NULL, document text NOT NULL
);
ALTER TABLE nudge.study_plans ENABLE ROW LEVEL SECURITY;
ALTER TABLE nudge.profile_electives ENABLE ROW LEVEL SECURITY;
ALTER TABLE nudge.planner_proposals ENABLE ROW LEVEL SECURITY;
