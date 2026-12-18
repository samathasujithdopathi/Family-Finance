# Family Finance Vault — Copilot Starter Pack

This pack is the product brief and low-token build guide for a private family finance PWA.

## Files

- `docs/PRODUCT_SPEC.md` — requirements, architecture, data rules, security model and acceptance criteria.
- `.github/copilot-instructions.md` — short instructions Copilot should apply throughout this repository.
- `docs/COPILOT_BUILD_PLAN.md` — short prompts to implement the product in phases and run the final test cycle.

## Recommended use in VS Code

1. Create an empty Git repository and open its root folder in VS Code.
2. Copy this pack's contents into the repository, preserving the `.github` and `docs` folders.
3. Open Copilot Chat in **Agent** mode.
4. Paste the **Kickoff prompt** below. Ask Copilot to complete Phase 0 only, then follow `docs/COPILOT_BUILD_PLAN.md` in order.
5. Review each diff and test result before moving to the next phase. Commit after every completed phase.
6. Do not paste the full product specification into every chat. It is already in the workspace; tell Copilot to consult the relevant section only.

## Kickoff prompt (paste once)

```text
You are the senior engineer for this repository. Read `.github/copilot-instructions.md` and `docs/PRODUCT_SPEC.md`. Use `docs/COPILOT_BUILD_PLAN.md` as the implementation sequence. First inspect the current workspace and complete Phase 0 only: report the repository state, identify risks or contradictions, propose the smallest implementation plan, and list the commands you will use. Do not generate application code yet. Do not ask questions for non-blocking choices; use the documented defaults. Keep responses concise and do not repeat the specification. Wait for my approval before Phase 1.
```

## Low-credit operating rule

After approving Phase 0, use only the short phase prompt from `docs/COPILOT_BUILD_PLAN.md`. Ask Copilot to work only on that phase, run only the relevant focused tests, and report changed files plus test commands/results. Run the complete test suite once after all phases and again after any final bug fixes. Avoid asking Copilot to re-explain the architecture or print entire files.

## Important security and delivery note

A generated application is not automatically secure or production-ready. Do not enter real financial data until the security checklist, access-isolation tests, backup restoration test and production deployment checks pass. Keep the VPS patched and maintain backups outside the VPS. A VPS provider can still access the underlying server; ordinary HTTPS and disk encryption do not provide zero-knowledge hosting.
