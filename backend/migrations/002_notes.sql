CREATE TABLE nudge.notes (
    code text NOT NULL, scheme int NOT NULL, module int NOT NULL,
    object_key text PRIMARY KEY, digest text NOT NULL, source_url text NOT NULL, pdf_url text NOT NULL,
    UNIQUE (code, scheme, module)
);
CREATE TABLE nudge.pages (
    object_key text REFERENCES nudge.notes, page int CHECK (page > 0),
    quality text NOT NULL, raw_text text NOT NULL, body text,
    embedding extensions.vector(768), model text,
    PRIMARY KEY (object_key,page)
);
ALTER TABLE nudge.notes ENABLE ROW LEVEL SECURITY;
ALTER TABLE nudge.pages ENABLE ROW LEVEL SECURITY;
