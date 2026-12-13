import concurrent.futures
import json
import requests

BOARDS = """openai netflix cursor atlassian snowflake notion hubspot doordash hashicorp confluent plaid appdirect remote cloudflare datadog stripe airbnb figma discord reddit roblox dropbox databricks elastic gitlab twilio asana coinbase brex ramp scaleai anthropic duolingo instacart affirm okta mongodb palantir spotify wealthfront linear deel perplexity elevenlabs vercel ramp rippling retool posthog supabase huggingface mistral cohere datarobot zapier automattic canva shopify wise revolut razorpay meesho swiggy phonepe""".split()
FEEDS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
}

def probe(item):
    kind, board = item
    result = {"kind": kind, "board": board}
    try:
        with requests.get(FEEDS[kind].format(board), timeout=(5, 15),
                          allow_redirects=False) as response:
            result["http"] = response.status_code
            response.raise_for_status()
            payload = response.json()
            jobs = payload if kind == "lever" else payload["jobs"]
            if not isinstance(jobs, list):
                raise ValueError("Invalid feed")
            result["count"] = len(jobs)
            result["publication_fields"] = sorted({k for j in jobs[:20]
                for k in j if any(x in k.lower() for x in ("publish", "posted", "created", "updated"))})
            result["status"] = "candidate" if jobs else "empty"
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        result["status"] = type(exc).__name__
    return result

if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(probe, [(kind, board) for board in sorted(set(BOARDS)) for kind in FEEDS]))
    with open("source-audit.json", "w", encoding="utf-8") as out:
        json.dump(results, out, indent=2)
    print(json.dumps([r for r in results if r["status"] == "candidate"], indent=2))
