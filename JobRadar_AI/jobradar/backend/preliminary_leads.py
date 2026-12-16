"""Separate India-first discovery leads: never promote a platform timestamp to verified."""
import csv
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

HEADERS = ["company","title","location","source","url","reported_at","timestamp_kind","status","identity"]
STATUS = "UNVERIFIED LEAD - check original publication, employer, eligibility and application status"

def normalized(value):
    return re.sub(r"[^\w]+"," ",str(value or "").casefold()).strip()

def fingerprint(company,title,location):
    return "|".join(normalized(x) for x in (company,title,location))

def key(row):
    return ("preliminary-lead",row["identity"])

def window(value,day,inside):
    return isinstance(value,str) and inside(value,day)

def normalize_unstop_approval(value):
    """Normalize only explicit timezone-aware approval timestamps, never updates."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.strptime(value, "%Y-%m-%d %H:%M:%S GMT%z")
        except ValueError:
            return None
    return dt.isoformat() if dt.tzinfo is not None else None

def build(day,jsearch,unstop,verified,inside,india_location,socialtap=None):
    out={}
    confirmed={fingerprint(r["company"],r["title"],r["location"]) for r in verified}
    def add(company,title,location,source,url,stamp,kind):
        identity=fingerprint(company,title,location)
        if not all((company,title,location,url)) or identity in confirmed or identity in out:
            return
        if not window(stamp,day,inside):
            return
        out[identity]=dict(zip(HEADERS,(company,title,location,source,url,stamp,kind,STATUS,identity)))
    for c in jsearch["candidates"]:
        if c.get("status") != "Unverified discovery candidate":
            continue
        if str(c.get("country","")).casefold() not in ("in","india") and not india_location(c.get("location")):
            continue
        links=c.get("linkedin_links") or []
        if links:
            add(c["company"],c["title"],c["location"] or "India","LinkedIn via JSearch",links[0],
                c.get("reported_posted_utc"),"API-reported posting time")
    for c in unstop["candidates"]:
        if not india_location(c.get("location")):
            continue
        # Approval is not original publication. Never substitute updated_at.
        add(c["company"],c["title"],c["location"],"Unstop",c["url"],
            normalize_unstop_approval(c.get("reported_approved_at")),"API-reported approval time; original publication unconfirmed")
    for post in (socialtap or {}).get("candidates",[]):
        if not window(post.get("published_at"),day,inside):
            continue
        identity="linkedin-post:"+post["id"]
        out.setdefault(identity,dict(zip(HEADERS,("Not confirmed","Hiring announcement - read original post","India mentioned; location unconfirmed","LinkedIn feed via SocialTap",post["url"],post["published_at"],"Post publication time, NOT vacancy publication time",STATUS,identity))))
    return list(out.values())

def path_for(directory,day):
    return Path(directory)/f"PRELIMINARY-leads-{day.isoformat()}.csv"

def write(directory,day,rows):
    path=path_for(directory,day)
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=HEADERS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k:("'"+str(row[k]) if str(row[k]).lstrip().startswith(("=","+","-","@")) else row[k]) for k in HEADERS})
    print("Separate preliminary leads:",len(rows))
    return path

def read(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        if reader.fieldnames != HEADERS:
            raise ValueError("Invalid preliminary lead headers")
        rows=list(reader)
    seen=set()
    for row in rows:
        if row["status"] != STATUS or not row["identity"] or row["identity"] in seen:
            raise ValueError("Invalid or duplicate preliminary lead")
        u=urlsplit(row["url"])
        if u.scheme!="https" or u.username or u.password or u.port not in (None,443):
            raise ValueError("Unsafe preliminary link")
        if row["source"]=="Unstop":
            ok=u.hostname in ("unstop.com","www.unstop.com") and u.path.startswith(("/jobs/","/internships/"))
        elif row["source"]=="LinkedIn via JSearch":
            ok=(u.hostname=="linkedin.com" or (u.hostname or "").endswith(".linkedin.com")) and u.path.startswith("/jobs/view/")
        elif row["source"]=="LinkedIn feed via SocialTap":
            ok=u.hostname in ("linkedin.com","www.linkedin.com") and bool(re.fullmatch(r"/feed/update/urn:li:activity:\d+/?",u.path)) and row["identity"]=="linkedin-post:"+u.path.rstrip("/").rsplit(":",1)[-1]
        else:
            ok=False
        if not ok:
            raise ValueError("Unexpected preliminary source")
        seen.add(row["identity"])
    return rows
