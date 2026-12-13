
import concurrent.futures
import json
import requests

# Global employer candidates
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
""".split()

# Indian employer candidates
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
atlan webengage whatfix highradius
gainsight mindtickle leadsquared
zeta openmoney niyo moneyview
lendingkart kreditbee indmoney
angelone policybazaar paisabazaar
acko digitinsurance
ninjacart dehaat agrim
udaan ofbusiness moglix
infra-market zetwerk
urbancompany nobroker
housing magicbricks
cars24 spinny carwale
games24x7 mpl nazara
unacademy vedantu upgrad
scaler simplilearn
masaischool codingninjas physicswallah
practo healthifyme cultfit healthplix
pharmeasy tata1mg
porter shiprocket delhivery
shadowfax blackbuck locus fareye
glance dailyhunt pocketfm kukufm
apna workindia
internshala cutshort hirect instahyre
hackerrank hackerearth interviewbit
""".split()

# AI, ML, DL and technology employers
BOARDS += """
nvidia amd intel arm qualcomm broadcom
cisco juniper arista
purestorage cohesity
sentinelone crowdstrike zscaler netskope
snyk wiz tenable rapid7 cyberark
digitalocean linode docker canonical
redhat suse grafana grafanalabs
clickhouse cockroachlabs timescale redis
redpanda airbyte fivetran
dbt-labs montecarlo
astronomer dagster prefect
weightsandbiases wandb neptuneai
comet modal togetherai fireworksai
groq cerebras sambanova lambda
runpod replicate baseten anyscale
deepgram assemblyai speechmatics
synthesia heygen runway pika
lumaai midjourney stabilityai characterai
replit sourcegraph tabnine codeium
windsurf stackblitz bolt lovable
langchain llamaindex pinecone weaviate
qdrant milvus zilliz chroma
dify flowise n8n make
airtable monday miro clickup coda
grammarly quora medium
substack patreon coursera udemy skillshare
todoist calendly typeform
intercom zendesk
oyster papayaglobal
checkoutcom adyen klarna
n26 monzo mercury chime
sofi robinhood kraken blockchain
chainalysis alchemy consensys polygon
aptoslabs solanalabs
bolttech
""".split()

# Additional software and engineering candidates
BOARDS += """
microsoft google amazon apple meta
salesforce oracle sap servicenow
adobe intuit workday
atlassian zoom slack
github gitkraken jetbrains
hashnode devrev
thoughtworks globant epam
publicissapient
tcs infosys wipro hcltech
techmahindra persistent
coforge mphasis
accenture cognizant capgemini
deloitte ey kpmg pwc
quantiphi fractal tigeranalytics
tredence latentview
sigmoid mathco
mu-sigma
nagarro
zensar
sonata-software
newrelic dynatrace
appdynamics
mixpanel amplitude
segment heap
launchdarkly
contentful sanity
netlify render railway flyio
temporal
planetscale neon
auth0 clerk
workos
posthog
airwallex
chargepoint
toast
samsara
flexport
gusto
justworks
faire
instabase
abnormal-security
vanta
drata
materialize
starburst
dremio
""".split()

# Normalize and remove duplicate identifiers
BOARDS = sorted({
    board.strip().lower()
    for board in BOARDS
    if board.strip()
})

# Public ATS endpoints
FEEDS = {
    "greenhouse":
        "https://boards-api.greenhouse.io/v1/boards/{}/jobs",

    "lever":
        "https://api.lever.co/v0/postings/{}?mode=json",

    "ashby":
        "https://api.ashbyhq.com/posting-api/job-board/{}",
}


def probe(item):
    kind, board = item

    url = FEEDS[kind].format(board)

    result = {
        "kind": kind,
        "board": board,
        "url": url,
        "count": 0,
        "ownership_verified": False
    }

    try:
        with requests.get(
            url,
            timeout=(5, 15),
            allow_redirects=False
        ) as response:

            result["http"] = response.status_code

            if response.status_code != 200:
                result["status"] = (
                    f"HTTP_{response.status_code}"
                )
                return result

            payload = response.json()

            jobs = (
                payload
                if kind == "lever"
                else payload["jobs"]
            )

            if not isinstance(jobs, list):
                raise ValueError("Invalid feed")

            if not all(
                isinstance(job, dict)
                for job in jobs
            ):
                raise ValueError("Invalid job records")

            result["count"] = len(jobs)

            result["publication_fields"] = sorted({
                key
                for job in jobs[:20]
                for key in job
                if any(
                    word in key.lower()
                    for word in (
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
        row for row in results
        if row["status"] == "candidate"
    ]

    empty = [
        row for row in results
        if row["status"] == "empty"
    ]

    failed = [
        row for row in results
        if row["status"] not in (
            "candidate", "empty"
        )
    ]

    total_listings = sum(
        row["count"]
        for row in candidates
    )

    print("\n========== AUDIT SUMMARY ==========")

    print(f"Employers checked: {len(BOARDS)}")
    print(f"Endpoints checked: {len(results)}")
    print(f"Candidate feeds: {len(candidates)}")
    print(f"Empty feeds: {len(empty)}")
    print(f"Failed endpoints: {len(failed)}")
    print(f"Raw job listings: {total_listings}")
    print("Employer ownership verification: Pending")

    print("\n========== CANDIDATE FEEDS ==========")

    print(json.dumps(candidates, indent=2))

    print("\nAudit saved to source-audit.json")
