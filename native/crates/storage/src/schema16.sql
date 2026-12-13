CREATE TABLE document_import_receipts (
    id INTEGER NOT NULL,
    project_id VARCHAR(36) NOT NULL,
    card_id VARCHAR(160) NOT NULL,
    payload_sha256 VARCHAR(64) NOT NULL,
    draft_revision INTEGER NOT NULL,
    question_id INTEGER,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_document_import_card UNIQUE (project_id, card_id),
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE SET NULL
);

CREATE TABLE knowledge_point_curriculums (
    id INTEGER NOT NULL,
    point_code VARCHAR(100) NOT NULL,
    version_code VARCHAR(50) NOT NULL,
    compulsory VARCHAR(100) NOT NULL,
    chapter VARCHAR(100) NOT NULL,
    knowledge VARCHAR(100) DEFAULT '' NOT NULL,
    reference_section VARCHAR(200) DEFAULT '' NOT NULL,
    level VARCHAR(20) NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_knowledge_point_curriculum_path UNIQUE (point_code, version_code, compulsory, chapter, knowledge, reference_section, level),
    CONSTRAINT ck_knowledge_point_curriculum_level CHECK (level IN ('leaf', 'parent', 'chapter')),
    FOREIGN KEY(point_code) REFERENCES knowledge_points (code) ON DELETE CASCADE
);

CREATE TABLE knowledge_points (
    code VARCHAR(100) NOT NULL,
    name VARCHAR(200) NOT NULL,
    original_name VARCHAR(200) NOT NULL,
    source VARCHAR(50) NOT NULL,
    aliases TEXT DEFAULT '[]' NOT NULL,
    PRIMARY KEY (code)
);

CREATE TABLE library_import_receipts (
    archive_sha256 VARCHAR(64) NOT NULL,
    imported_at DATETIME NOT NULL,
    question_count INTEGER NOT NULL,
    PRIMARY KEY (archive_sha256)
);

CREATE TABLE paper_questions (
    id INTEGER NOT NULL,
    paper_id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    order_index INTEGER,
    score INTEGER,
    PRIMARY KEY (id),
    CONSTRAINT uq_paper_question_order UNIQUE (paper_id, order_index),
    CONSTRAINT ck_paper_question_score_nonnegative CHECK (score >= 0),
    FOREIGN KEY(paper_id) REFERENCES papers (id) ON DELETE CASCADE,
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE
);

CREATE TABLE papers (
    id INTEGER NOT NULL,
    title VARCHAR(200) NOT NULL,
    subtitle VARCHAR(200),
    paper_type VARCHAR(50),
    total_score INTEGER,
    metadata_json TEXT,
    created_at DATETIME,
    PRIMARY KEY (id)
);

CREATE TABLE question_curriculums (
    id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    version_code VARCHAR(50) NOT NULL,
    compulsory VARCHAR(100),
    chapter VARCHAR(100),
    knowledge VARCHAR(100),
    PRIMARY KEY (id),
    CONSTRAINT uq_question_curriculum_version UNIQUE (question_id, version_code),
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE
);

CREATE TABLE question_fingerprints (
    question_id INTEGER NOT NULL,
    fingerprint_version INTEGER NOT NULL,
    content_revision_hash VARCHAR(64) DEFAULT '' NOT NULL,
    exact_hash VARCHAR(64) DEFAULT '' NOT NULL,
    critical_math_hash VARCHAR(64) DEFAULT '' NOT NULL,
    answer_hash VARCHAR(64) DEFAULT '' NOT NULL,
    simhash_hex VARCHAR(32) DEFAULT '' NOT NULL,
    token_count INTEGER DEFAULT 0 NOT NULL,
    choice_count INTEGER DEFAULT 0 NOT NULL,
    figure_count INTEGER DEFAULT 0 NOT NULL,
    visible_image_hashes TEXT DEFAULT '[]' NOT NULL,
    tikz_hashes TEXT DEFAULT '[]' NOT NULL,
    text_band0 VARCHAR(16) DEFAULT '' NOT NULL,
    text_band1 VARCHAR(16) DEFAULT '' NOT NULL,
    text_band2 VARCHAR(16) DEFAULT '' NOT NULL,
    text_band3 VARCHAR(16) DEFAULT '' NOT NULL,
    text_band4 VARCHAR(16) DEFAULT '' NOT NULL,
    text_band5 VARCHAR(16) DEFAULT '' NOT NULL,
    text_band6 VARCHAR(16) DEFAULT '' NOT NULL,
    text_band7 VARCHAR(16) DEFAULT '' NOT NULL,
    band0 INTEGER DEFAULT 0 NOT NULL,
    band1 INTEGER DEFAULT 0 NOT NULL,
    band2 INTEGER DEFAULT 0 NOT NULL,
    band3 INTEGER DEFAULT 0 NOT NULL,
    band4 INTEGER DEFAULT 0 NOT NULL,
    band5 INTEGER DEFAULT 0 NOT NULL,
    band6 INTEGER DEFAULT 0 NOT NULL,
    band7 INTEGER DEFAULT 0 NOT NULL,
    status VARCHAR(20) DEFAULT 'pending' NOT NULL,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (question_id, fingerprint_version),
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE
);

CREATE TABLE question_knowledge_points (
    id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    point_code VARCHAR(100) NOT NULL,
    role VARCHAR(20) DEFAULT 'main' NOT NULL,
    status VARCHAR(20) DEFAULT 'confirmed' NOT NULL,
    position INTEGER DEFAULT '0' NOT NULL,
    scope TEXT DEFAULT 'null' NOT NULL,
    evidence_source TEXT DEFAULT 'null' NOT NULL,
    evidence TEXT DEFAULT 'null' NOT NULL,
    reason TEXT DEFAULT 'null' NOT NULL,
    origin TEXT DEFAULT 'null' NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_question_knowledge_point UNIQUE (question_id, point_code),
    CONSTRAINT ck_question_knowledge_point_position CHECK (position >= 0),
    CONSTRAINT ck_question_knowledge_point_role CHECK (role IN ('main', 'auxiliary')),
    CONSTRAINT ck_question_knowledge_point_status CHECK (status IN ('confirmed', 'suggested')),
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE,
    FOREIGN KEY(point_code) REFERENCES knowledge_points (code) ON DELETE CASCADE
);

CREATE TABLE question_references (
    id INTEGER NOT NULL,
    source_question_id INTEGER NOT NULL,
    target_question_id INTEGER,
    field VARCHAR(30) NOT NULL,
    start INTEGER NOT NULL,
    "end" INTEGER NOT NULL,
    text TEXT NOT NULL,
    label_key VARCHAR(100) DEFAULT '' NOT NULL,
    book_key VARCHAR(200) DEFAULT '' NOT NULL,
    field_sha256 VARCHAR(64) NOT NULL,
    prefix TEXT DEFAULT '' NOT NULL,
    suffix TEXT DEFAULT '' NOT NULL,
    resolution_state VARCHAR(20) DEFAULT 'unresolved' NOT NULL,
    reason VARCHAR(100) DEFAULT '' NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_question_reference_occurrence UNIQUE (source_question_id, field, start, "end", label_key),
    CONSTRAINT ck_question_reference_field CHECK (field IN ('content', 'answer_markdown', 'review')),
    CONSTRAINT ck_question_reference_span CHECK (start >= 0 AND end > start),
    CONSTRAINT ck_question_reference_state CHECK (resolution_state IN ('resolved', 'unresolved', 'ambiguous')),
    CONSTRAINT ck_question_reference_target_state CHECK (resolution_state = 'resolved' OR target_question_id IS NULL),
    FOREIGN KEY(source_question_id) REFERENCES questions (id) ON DELETE CASCADE,
    FOREIGN KEY(target_question_id) REFERENCES questions (id) ON DELETE SET NULL
);

CREATE TABLE question_source_labels (
    id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    book_key VARCHAR(200) NOT NULL,
    label_key VARCHAR(100) NOT NULL,
    original_label VARCHAR(200) NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_question_source_label UNIQUE (question_id, book_key, label_key),
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE
);

CREATE TABLE question_sub_knowledge (
    id INTEGER NOT NULL,
    curriculum_id INTEGER NOT NULL,
    compulsory VARCHAR(100) NOT NULL,
    chapter VARCHAR(100) NOT NULL,
    knowledge VARCHAR(100) NOT NULL,
    position INTEGER DEFAULT '0' NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_question_sub_knowledge_path UNIQUE (curriculum_id, compulsory, chapter, knowledge),
    CONSTRAINT ck_question_sub_knowledge_position CHECK (position >= 0),
    FOREIGN KEY(curriculum_id) REFERENCES question_curriculums (id) ON DELETE CASCADE
);

CREATE TABLE questions (
    id INTEGER NOT NULL,
    display_order INTEGER,
    content TEXT NOT NULL,
    question_type VARCHAR(50),
    category_compulsory VARCHAR(100),
    category_chapter VARCHAR(100),
    category_knowledge VARCHAR(100),
    difficulty VARCHAR(50),
    source VARCHAR(200),
    answer_markdown TEXT,
    review TEXT,
    association_group_id VARCHAR(100),
    image_paths TEXT,
    tikz_code TEXT,
    tikz_reference_image_path TEXT,
    content_tikz_assets TEXT,
    answer_tikz_assets TEXT,
    figure_align VARCHAR(50),
    figure_align_custom BOOLEAN DEFAULT '0' NOT NULL,
    figure_size VARCHAR(20) DEFAULT 'auto' NOT NULL,
    image_layouts TEXT DEFAULT '{}' NOT NULL,
    tags TEXT,
    usage_count INTEGER,
    created_at DATETIME,
    PRIMARY KEY (id),
    CONSTRAINT ck_questions_display_order_positive CHECK (display_order IS NULL OR display_order > 0)
);

CREATE INDEX idx_knowledge_point_curriculums_lookup ON knowledge_point_curriculums (version_code, compulsory, chapter, knowledge, point_code);

CREATE INDEX idx_question_fingerprints_band0 ON question_fingerprints (fingerprint_version, band0, token_count);

CREATE INDEX idx_question_fingerprints_band1 ON question_fingerprints (fingerprint_version, band1, token_count);

CREATE INDEX idx_question_fingerprints_band2 ON question_fingerprints (fingerprint_version, band2, token_count);

CREATE INDEX idx_question_fingerprints_band3 ON question_fingerprints (fingerprint_version, band3, token_count);

CREATE INDEX idx_question_fingerprints_band4 ON question_fingerprints (fingerprint_version, band4, token_count);

CREATE INDEX idx_question_fingerprints_band5 ON question_fingerprints (fingerprint_version, band5, token_count);

CREATE INDEX idx_question_fingerprints_band6 ON question_fingerprints (fingerprint_version, band6, token_count);

CREATE INDEX idx_question_fingerprints_band7 ON question_fingerprints (fingerprint_version, band7, token_count);

CREATE INDEX idx_question_fingerprints_exact ON question_fingerprints (fingerprint_version, exact_hash);

CREATE INDEX idx_question_fingerprints_text_band0 ON question_fingerprints (fingerprint_version, text_band0, token_count);

CREATE INDEX idx_question_fingerprints_text_band1 ON question_fingerprints (fingerprint_version, text_band1, token_count);

CREATE INDEX idx_question_fingerprints_text_band2 ON question_fingerprints (fingerprint_version, text_band2, token_count);

CREATE INDEX idx_question_fingerprints_text_band3 ON question_fingerprints (fingerprint_version, text_band3, token_count);

CREATE INDEX idx_question_fingerprints_text_band4 ON question_fingerprints (fingerprint_version, text_band4, token_count);

CREATE INDEX idx_question_fingerprints_text_band5 ON question_fingerprints (fingerprint_version, text_band5, token_count);

CREATE INDEX idx_question_fingerprints_text_band6 ON question_fingerprints (fingerprint_version, text_band6, token_count);

CREATE INDEX idx_question_fingerprints_text_band7 ON question_fingerprints (fingerprint_version, text_band7, token_count);

CREATE INDEX idx_question_knowledge_points_filter ON question_knowledge_points (point_code, role, status, question_id);

CREATE INDEX idx_question_references_unresolved ON question_references (book_key, label_key, resolution_state);

CREATE INDEX idx_question_source_labels_lookup ON question_source_labels (book_key, label_key, question_id);

CREATE INDEX idx_questions_created_at_id ON questions (created_at, id);

CREATE INDEX idx_questions_display_order ON questions (display_order);

CREATE INDEX ix_document_import_receipts_question_id ON document_import_receipts (question_id);

CREATE INDEX ix_knowledge_point_curriculums_point_code ON knowledge_point_curriculums (point_code);

CREATE INDEX ix_knowledge_points_name ON knowledge_points (name);

CREATE INDEX ix_paper_questions_id ON paper_questions (id);

CREATE INDEX ix_paper_questions_paper_id ON paper_questions (paper_id);

CREATE INDEX ix_paper_questions_question_id ON paper_questions (question_id);

CREATE INDEX ix_papers_id ON papers (id);

CREATE INDEX ix_question_curriculums_chapter ON question_curriculums (chapter);

CREATE INDEX ix_question_curriculums_compulsory ON question_curriculums (compulsory);

CREATE INDEX ix_question_curriculums_id ON question_curriculums (id);

CREATE INDEX ix_question_curriculums_knowledge ON question_curriculums (knowledge);

CREATE INDEX ix_question_curriculums_question_id ON question_curriculums (question_id);

CREATE INDEX ix_question_curriculums_version_code ON question_curriculums (version_code);

CREATE INDEX ix_question_knowledge_points_question_id ON question_knowledge_points (question_id);

CREATE INDEX ix_question_references_source_question_id ON question_references (source_question_id);

CREATE INDEX ix_question_references_target_question_id ON question_references (target_question_id);

CREATE INDEX ix_question_source_labels_question_id ON question_source_labels (question_id);

CREATE INDEX ix_question_sub_knowledge_curriculum_id ON question_sub_knowledge (curriculum_id);

CREATE INDEX ix_questions_association_group_id ON questions (association_group_id);

CREATE INDEX ix_questions_category_chapter ON questions (category_chapter);

CREATE INDEX ix_questions_category_compulsory ON questions (category_compulsory);

CREATE INDEX ix_questions_category_knowledge ON questions (category_knowledge);

CREATE INDEX ix_questions_difficulty ON questions (difficulty);

CREATE INDEX ix_questions_id ON questions (id);

CREATE INDEX ix_questions_question_type ON questions (question_type);

CREATE INDEX ix_questions_usage_count ON questions (usage_count);
