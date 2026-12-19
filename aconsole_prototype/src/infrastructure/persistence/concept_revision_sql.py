"""SQL text for the K01 concept revision store."""

from __future__ import annotations

SELECT_HEAD = "SELECT project_id, current_revision FROM concept_documents WHERE slug = ?"
SELECT_HEAD_FOR_PROJECT = (
    "SELECT current_revision FROM concept_documents WHERE slug = ? AND project_id = ?"
)
INSERT_DOCUMENT = """
INSERT INTO concept_documents (
    slug, project_id, title, status, current_revision,
    created_at_epoch_ms, updated_at_epoch_ms
) VALUES (?, ?, ?, ?, ?, ?, ?)
""".strip()
UPDATE_HEAD = """
UPDATE concept_documents
SET current_revision = ?, title = ?, updated_at_epoch_ms = ?
WHERE slug = ? AND project_id = ? AND current_revision = ?
""".strip()
INSERT_REVISION = """
INSERT INTO concept_revisions (
    revision_id, concept_slug, revision_num, research_mode, summary,
    markdown_content, sources_json, prompt_used, verified_commit_oid,
    author_role, created_at_epoch_ms, title
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
""".strip()

SELECT_HISTORY = """
SELECT
    r.revision_id, r.concept_slug, r.revision_num, r.research_mode,
    r.summary, r.markdown_content, r.sources_json, r.prompt_used,
    r.verified_commit_oid, r.author_role, r.created_at_epoch_ms,
    d.title, d.status, d.project_id
FROM concept_revisions AS r
JOIN concept_documents AS d ON d.slug = r.concept_slug
WHERE r.concept_slug = ? AND d.project_id = ?
ORDER BY r.revision_num
""".strip()
SELECT_REVISION = """
SELECT
    r.revision_id, r.concept_slug, r.revision_num, r.research_mode,
    r.summary, r.markdown_content, r.sources_json, r.prompt_used,
    r.verified_commit_oid, r.author_role, r.created_at_epoch_ms,
    d.title, d.status, d.project_id
FROM concept_revisions AS r
JOIN concept_documents AS d ON d.slug = r.concept_slug
WHERE r.concept_slug = ? AND r.revision_num = ? AND d.project_id = ?
LIMIT 1
""".strip()

__all__ = [
    "INSERT_DOCUMENT",
    "INSERT_REVISION",
    "SELECT_HEAD",
    "SELECT_HEAD_FOR_PROJECT",
    "SELECT_HISTORY",
    "SELECT_REVISION",
    "UPDATE_HEAD",
]
