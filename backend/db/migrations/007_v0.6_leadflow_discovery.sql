-- v0.6 LeadFlow discovery and transparent qualification.
-- Additive only: existing lead, source, and qualification rows remain valid.

-- Every source record now carries an explicit verification status. Discovery
-- and CSV imports start as "unverified"; no verification is inferred.
ALTER TABLE lead_sources ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'unverified';

-- Structured, inspectable qualification output. The legacy rationale and
-- evidence columns remain the canonical fallback for older rows.
ALTER TABLE qualifications ADD COLUMN breakdown_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE qualifications ADD COLUMN limitations_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE qualifications ADD COLUMN confidence_json TEXT NOT NULL DEFAULT '{}';
