# Repository instructions — Family Finance Vault

- Treat `docs/PRODUCT_SPEC.md` as the source of truth and follow `docs/COPILOT_BUILD_PLAN.md` in order. Read only relevant sections; do not repeatedly restate the documents.
- Build a single Django full-stack application using Django templates, accessible HTML, CSS and minimal vanilla JavaScript. PostgreSQL is the database. Do not add React, Next.js, a separate API framework, Supabase, Redis, microservices or external analytics.
- Prefer Django built-ins and the Python standard library. Add a dependency only when it materially improves security or meets a stated requirement; explain why and pin it.
- Keep changes small and phase-scoped. Inspect existing code before editing. Reuse existing modules. Do not recreate, rename or rewrite working files without a reason.
- Use `Decimal`/`DecimalField` for money; never use binary floats. Use `Asia/Kolkata`, INR and explicit date-boundary tests. Never silently overwrite historical financial records.
- Every household-owned record must be scoped through the authenticated user's active household. Deny by default. Test that a user from another household cannot view, change, export or delete records by changing an ID or URL.
- Use Django ORM and parameterised queries. Keep secrets in environment variables, never in source control. Never log passwords, session tokens, card details or financial amounts.
- Do not store full card numbers, CVVs, bank credentials or UPI PINs. Do not cache authenticated pages or financial data in the PWA service worker, Cache API, localStorage or IndexedDB.
- Use Django forms, CSRF protection, secure sessions/cookies, output escaping and server-side validation. Do not disable a security control to make a test pass.
- Historical entries must be voided/corrected with an audit trail, not hard-deleted. Any balance or report formula must be documented and tested against double-counting.
- For each task: make the smallest complete change, run focused tests and relevant checks, fix failures, then report changed files and exact commands/results. Do not claim tests passed unless they were actually run.
- Do not deploy, run destructive commands, alter production data, or request/print secrets. Ask before irreversible actions or when a real credential/provider decision is essential.
- Keep output concise: no full-file dumps, no repeated plans, and no unrelated refactors.
