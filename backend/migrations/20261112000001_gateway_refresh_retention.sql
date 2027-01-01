-- Preserve last-good responses during requeue/failure. Expired responses remain
-- ineligible for normal reads; completed jobs must still have all freshness fields.
ALTER TABLE published.gateway_jobs DROP CONSTRAINT gateway_jobs_check;
ALTER TABLE published.gateway_jobs ADD CONSTRAINT gateway_jobs_completion_fields
    CHECK (state <> 'completed' OR
           (response_status IS NOT NULL AND generated_at IS NOT NULL AND fresh_until IS NOT NULL));
