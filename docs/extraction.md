# Extraction handoff

Implements [S02–04](brd.md) using [ADR 03](architecture-review.md). Run `.venv/bin/python -m pytest -q tests/test_extraction.py`. The caller owns case authorization, review history, cross-document conflicts, audit, and redaction.

## ADR EX1 — Ground values in printed rows

For the synthetic pilot, use the form heading and field labels in `extraction.SCHEMAS` as the primary recognizer. This keeps exact strings and leading zeros. Missing values stay absent. A type must have a unique recognized heading for automatic acceptance. Parse one colon-separated field per line. Preserve the original line box, one-based page and raw value. An unlocatable recognized field aborts extraction. Keep these raw results in restricted storage. Never send them directly to a browser or log.

Extend a type by registering the type, title, allowed fields, aliases, validators and tests. Supply synthetic examples across formats. Update permission and masking rules, publication, typed queries and truth labels before enabling the type. Single-line forms limit recall on tables and wrapped addresses.

## ADR EX2 — Bound model influence

An optional trusted, in-process, region-local model callback receives JSON with unfamiliar labels and an allowed field list. Its JSON response maps known row IDs to field names. The service takes the value exclusively from the original row. Unknown rows and out-of-schema fields are ignored. Model suggestions always require review. No weights or external inference are configured by default. An approved model and independent evaluation are prerequisites to using this path beyond adapter tests.

## ADR EX3 — Keep suspect readings for review

Use the lower of line quality and 0.99 for a known title or 0.98 for a labeled field. Unknown and conflicting titles score 0.5 and 0.25. Cap model or ambiguous OCR labels at 0.75, conflicting readings at 0.6 and invalid values at 0.4. Type and field must each reach 0.85. Scores are provisional heuristics. Validate calibration on the designated split before deployment. A high score alone cannot establish ownership, authenticity or permission.

Apply form-specific format checks and Verhoeff checksum validation. Treat ranges and syntactic patterns as sandbox assumptions pending bank confirmation. Never repair ambiguous characters in an identifier. During development OCR misread a zero as a letter in IFSC and altered a UPI provider. Syntactically valid errors can survive these checks. Evaluate exact transcription independently of review.
