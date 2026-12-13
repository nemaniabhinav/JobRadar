# JobRadar AI — runnable starter

Docker Compose deployment for a Linux cloud VM. Includes FastAPI, Next.js, PostgreSQL, Selenium adapter, three ATS feed adapters, Excel reports and optional SMTP. No live integration tests have been performed. Do not expose publicly without authentication and TLS.

## Setup
1. Install Docker Engine and Docker Compose v2 on a cloud VM (suggested 2 vCPU, 4 GB RAM). Keep it running continuously.
2. Copy `.env.example` to `.env`. Set a random alphanumeric DB_PASSWORD and a long random SCAN_API_TOKEN (generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`). Keep the token private; Compose passes it only to the backend and server-side frontend proxy. Remove the example board and enter actual public board slugs for employers whose feed usage is permitted. Greenhouse board URLs, Lever jobs URLs and Ashby job board URLs contain the slug. Multiple slugs are comma separated. No credentials are needed for public ATS feeds where permitted.
3. Run `docker compose up -d --build` and `docker compose logs -f backend`.
4. On your own computer use `ssh -L 3000:localhost:3000 USER@SERVER_IP` then open http://localhost:3000. Click Run scan. Check Source Health. The tunnel is intentionally private; use an authenticated HTTPS reverse proxy for public access.
5. Configure SMTP_HOST, SMTP_USER, SMTP_PASSWORD and REPORT_TO for optional email. For Gmail use an app password if your account supports it, not your main password. Restart with `docker compose up -d --force-recreate backend`.
6. Reports are scheduled for 18:00 Asia/Kolkata; scans at 06:00, 10:00, 13:00, 16:00 and 17:15. Download from the dashboard. Persistent Docker volumes store history and reports. Back up both volumes. Do not use `docker compose down -v` unless deleting data intentionally.

## Selenium
Set SELENIUM_SOURCES to a JSON array with entries such as `[{"company":"Example","url":"https://example.com/careers","permission_confirmed":true,"card":".job-card","title":".job-title","location":".location","link":"a"}]`. Replace selectors with actual permitted page selectors. The example is not a working source. No CAPTCHA bypass, login automation or pagination is included. Use official feeds or authorized alerts for LinkedIn, Indeed, Naukri and other restricted portals.

## Limitations and operational checks
- Only configured ATS boards and permitted Selenium pages are collected; no preconfigured 40-platform coverage. Board identifiers and selectors require validation.
- Geography and technology filtering are keyword heuristics. Remote listings may have country restrictions. Missing locations can be excluded.
- Deduplication uses normalized company/title/location; distinct requisitions can merge, aliases can escape deduplication. No semantic AI matching is implemented.
- Official feed presence is evidence, not independent link or employer verification. Unknown posting dates are flagged. Reports include newly discovered, not necessarily newly posted, jobs. No historical baseline is automatically excluded on first run.
- Reports contain New Jobs, Needs Review and Source Health. No application tracker or resume ranking yet. Reports are generated once per day; review sheet intentionally repeats uncertain records from the main sheet.
- Scheduler requires a continuously running single backend process. Slow scans may delay delivery; outages can miss scheduled runs. No guaranteed 6 PM delivery, automatic email retries, or distributed scheduling. Monitor logs and SMTP status.
- No public authentication, no automated application submission. Do not expose the API or dashboard directly. No secrets should be committed.

## Troubleshooting
`docker compose ps`, `docker compose logs --tail=100 backend`, `docker compose logs --tail=100 frontend`. For a manual report: `docker compose exec backend python -c 'from main import report; report()'` (finalizes today's report; use only after scans finish). Restart with `docker compose restart backend`.
