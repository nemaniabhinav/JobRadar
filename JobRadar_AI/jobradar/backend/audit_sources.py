
import concurrent.futures
import json
import requests

# Existing global employer candidates
BOARDS = """
openai netflix cursor atlassian snowflake
notion hubspot doordash hashicorp confluent
plaid appdirect remote cloudflare datadog
stripe airbnb figma discord reddit roblox
dropbox databricks elastic gitlab twilio
asana coinbase brex ramp scaleai anthropic
duolingo instacart affirm okta mongodb
palantir spotify wealthfront linear deel
perplexity elevenlabs vercel rippling
retool posthog supabase huggingface mistral
cohere datarobot zapier automattic canva
shopify wise revolut
razorpay meesho swiggy phonepe
""".split()

# Expanded Indian and technology employer candidates
BOARDS += """
razorpay phonepe paytm cred groww zerodha
meesho flipkart swiggy zomato zepto
freshworks chargebee postman browserstack
clevertap moengage cashfree juspay
slice upstox smallcase dream11
inmobi glancesoftware sharechat
darwinbox innovaccer hasura
sarvamai krutrim yellowai
observeai uniphore madstreetden
sprinklr nutanix rubrik
thoughtspot tekion
""".split()

# Remove duplicate employer identifiers
BOARDS = sorted(set(BOARDS))

# Public ATS endpoints
FEEDS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
}


def probe(item):
    kind, board = item

    result = {
        "kind": kind,
        "board": board
    }

    try:
        with requests.get(
            FEEDS[kind].format(board),
            timeout=(5, 15),
            allow_redirects=False
        ) as response:

            result["http"] = response.status_code
            response.raise_for_status()

            payload = response.json()

            jobs = (
                payload
                if kind == "lever"
                else payload["jobs"]
            )

            if not isinstance(jobs, list):
                raise ValueError("Invalid feed")

            result["count"] = len(jobs)

            result["publication_fields"] = sorted({
                k
                for j in jobs[:20]
                for k in j
                if any(
                    x in k.lower()
                    for x in (
                        "publish",
                        "posted",
                        "created",
                        "updated"
                    )
                )
            })

            result["status"] = (
                "candidate" if jobs else "empty"
            )

    except (
        requests.RequestException,
        ValueError,
        KeyError,
        TypeError
    ) as exc:
        result["status"] = type(exc).__name__

    return result


if __name__ == "__main__":

    tasks = [
        (kind, board)
        for board in BOARDS
        for kind in FEEDS
    ]

    print("JobRadar AI - Employer Source Audit")
    print(f"Employer candidates: {len(BOARDS)}")
    print(f"ATS platforms: {len(FEEDS)}")
    print(f"Total endpoints to check: {len(tasks)}")

    with concurrent.futures.ThreadPoolExecutor(
        max_workers=6
    ) as pool:
        results = list(pool.map(probe, tasks))

    with open(
        "source-audit.json",
        "w",
        encoding="utf-8"
    ) as out:
        json.dump(results, out, indent=2)

    candidates = [
        r for r in results
        if r["status"] == "candidate"
    ]

    empty = [
        r for r in results
        if r["status"] == "empty"
    ]

    failed = [
        r for r in results
        if r["status"] not in ("candidate", "empty")
    ]

    print("\n========== AUDIT SUMMARY ==========")
    print(f"Employers checked: {len(BOARDS)}")
    print(f"Endpoints checked: {len(results)}")
    print(f"Candidate feeds: {len(candidates)}")
    print(f"Empty feeds: {len(empty)}")
    print(f"Failed endpoints: {len(failed)}")

    print("\n========== CANDIDATE FEEDS ==========")
    print(json.dumps(candidates, indent=2))

    print("\nAudit saved to source-audit.json")
