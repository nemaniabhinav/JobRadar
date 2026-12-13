# JobRadar V3 — private preview

JobRadar collects public vacancies from recognized ATS feeds, verifies the employer-to-board relationship from official careers pages, filters and deduplicates listings, and produces Excel reports. The V3 preview is intentionally private and is not ready for public exposure.

## Current source-verification design

- Employer career pages in `backend/employer_discovery.py` are discovery candidates, not trusted employers.
- On each scan, JobRadar fetches each candidate's official HTTPS careers page and extracts links to recognized Greenhouse, Lever, and Ashby hosts.
- Provider and board slug are discovered from the link; no slug is guessed.
- A board is accepted only when the official page directly links to that exact board.
- Every collected listing URL must match the same ATS provider and board slug.
- Redirected, inaccessible, unrecognized, or unlinked sources are rejected.
- Discovery is account-free. No job applications, LinkedIn/Unstop accounts, or manual company approvals are required.
- The initial candidate list is deliberately small. A candidate is not confirmed unless its official page proves the ATS link.

## External source integration status

- LinkedIn: intentionally disabled until an authorized, supported API integration is available. JobRadar does not scrape LinkedIn pages or access member accounts. LinkedIn's API terms prohibit scraping/crawling content outside its APIs, and applicable job-data API access is restricted to approved programs.
- Unstop: intentionally disabled until a documented public API or explicit integration permission is verified. JobRadar does not rely on undocumented website endpoints.
- These are honest blocked statuses, not completed integrations. The automated source audit reports their readiness so they cannot silently appear as active sources.
- Greenhouse, Lever and Ashby remain the supported public ATS feed adapters, and employer ownership must still be proven from the official careers page.

## Run locally / private VM

1. Use a Linux VM with Docker Engine and Docker Compose v2.
2. Copy `.env.example` to `.env`.
3. Set a strong random `DB_PASSWORD` and `SCAN_API_TOKEN`. Generate a token with:
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
   Keep `.env` private and never commit it.
4. Start the stack:
   ```bash
   docker compose up -d --build
   docker compose logs -f backend
   ```
5. The dashboard is bound to `127.0.0.1:3000`. Use an SSH tunnel from your own computer:
   ```bash
   ssh -L 3000:localhost:3000 USER@SERVER_IP
   ```
   Then open `http://localhost:3000`.
6. Configure SMTP variables only if email delivery is required.

## Collection and reporting

- Recognized feeds: Greenhouse, Lever, Ashby.
- Scheduled scans: 06:00, 10:00, 13:00, 16:00 and 17:15 Asia/Kolkata.
- Daily Excel report: 18:00 Asia/Kolkata.
- PostgreSQL stores listings, source health and report content.
- Excel exports include filtering categories, source health, rejection summaries and explicit verification states.
- Public feed presence is not treated as proof of employer ownership; the official-page link is required for V3 verified results.
- The standard dashboard's historical feed-only report remains clearly separate from the strict V3 verified report.

## Current limitations — not public-launch ready

- Employer discovery currently checks the candidate careers pages listed in `SEEDS`; it does not crawl the entire web or claim coverage of 40+ job platforms.
- Only direct links to the recognized ATS hosts are currently supported.
- Location, seniority and role matching are rule-based and may need human review.
- Remote job location text does not prove that an applicant in every country is eligible.
- Unknown posting dates and missing eligibility evidence are not invented.
- The deployment has no public user authentication or public-facing TLS configuration. Keep it private behind localhost/SSH until authentication, authorization, rate limiting, backups, monitoring and deployment checks are completed.
- No job application submission or account login automation is included.

## V3 verification and scheduling

Pushes to `jobradar-v2` run backend tests and a frontend production build. The final report-producing preview workflow is manual-only and must not be run until the full implementation and CI review are complete. The daily workflow's cron includes an 18:00 Asia/Kolkata report run and requires `DATABASE_URL`, `RESEND_API_KEY`, and `REPORT_TO`. GitHub scheduled workflows execute from the repository's default branch; while `main` remains the default and the V3 work remains only on `jobradar-v2`, the cron schedule is configured but is not active. Manual dispatch is available only when the workflow exists on the default branch and GitHub Actions permissions allow it.

The configured Resend sender is currently the Resend onboarding sender; production delivery may require a verified sender domain. Presence of repository secrets does not prove that their values are valid or that email delivery succeeded. A real delivery test is still required.

## Data safety

Back up the PostgreSQL and reports volumes. Do not run `docker compose down -v` unless intentionally deleting all stored data.
