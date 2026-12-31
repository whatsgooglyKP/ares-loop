CREATE INDEX IF NOT EXISTS idx_projects_category ON projects (category);
CREATE INDEX IF NOT EXISTS idx_projects_name ON projects (name);
CREATE INDEX IF NOT EXISTS idx_projects_skills ON projects USING GIN (skills);
CREATE INDEX IF NOT EXISTS idx_projects_updated_at ON projects (updated_at);
CREATE INDEX IF NOT EXISTS idx_projects_card_json ON projects USING GIN (card_json);
