"""Separate India-first discovery leads: never promote a platform timestamp to verified."""
import csv
import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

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


PUBLIC_PLATFORMS = ("LinkedIn", "Unstop", "Naukri", "Employer")
PUBLIC_MANIFEST = Path(__file__).with_name("public-search-leads.json")

def public_url_ok(url, platform):
    """Allow only known job-detail HTTPS URLs, without fetching any URL."""
    try:
        u = urlsplit(url)
        if u.scheme != "https" or u.username or u.password or u.port not in (None,443):
            return False
        host = u.hostname or ""
        if host == "getfirsthire.com" and re.fullmatch(r"/jobs/[A-Za-z0-9_-]+/?", u.path):
            return platform in PUBLIC_PLATFORMS
        if platform == "LinkedIn":
            return (host == "linkedin.com" or host.endswith(".linkedin.com")) and u.path.startswith("/jobs/view/")
        if platform == "Unstop":
            return host in ("unstop.com","www.unstop.com","api.unstop.com") and u.path.startswith(("/jobs/","/internships/"))
        if platform == "Naukri":
            return host in ("naukri.com","www.naukri.com") and u.path.startswith("/job-listings-")
        if platform == "Employer":
            return host in ("boards.greenhouse.io","job-boards.greenhouse.io","jobs.lever.co","jobs.eu.lever.co","jobs.ashbyhq.com") and len(u.path.strip("/").split("/")) >= 2
    except (ValueError, TypeError, AttributeError):
        pass
    return False

def public_search_rows(day, inside, india_location, verified, existing, path=None):
    """Read dated search evidence, never classify it as a verified vacancy."""
    path = Path(path or PUBLIC_MANIFEST)
    try:
        if path.stat().st_size > 1000000:
            raise ValueError("oversized public search input")
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print("Public search manifest missing; continuing with integrated sources.")
        return []
    except (OSError, ValueError, UnicodeError):
        print("Public search manifest invalid; continuing with integrated sources.")
        return []
    if not isinstance(data,dict) or data.get("day") != day.isoformat() or not isinstance(data.get("rows"),list):
        print("Public search manifest stale or invalid; ignoring.")
        return []
    seen = {(normalized(r["company"]),normalized(r["title"])) for r in list(verified)+list(existing)}
    result=[]
    for item in data["rows"][:500]:
        if not isinstance(item,dict):
            continue
        fields = [item.get(k) for k in ("company","title","location","platform","url","reported_at")]
        if not all(isinstance(v,str) and 0<len(v)<=3000 and not v.lstrip().startswith(("=","+","-","@")) for v in fields):
            continue
        company,title,location,platform,url,stamp=fields
        if platform not in PUBLIC_PLATFORMS or not public_url_ok(url,platform) or not window(stamp,day,inside):
            continue
        if str(item.get("country","")).casefold() != "india" and not india_location(location):
            continue
        if company.strip().casefold() in ("unknown","not confirmed","not disclosed"):
            continue
        key=(normalized(company),normalized(title))
        if key in seen:
            continue
        seen.add(key)
        identity=fingerprint(company,title,location)
        result.append(dict(zip(HEADERS,(company,title,location,"Public search: "+platform,url,stamp,"Public source-reported posting time; original publication unconfirmed",STATUS,identity))))
    print("Public search candidates accepted as preliminary leads:",len(result))
    return result

def workbook_path(directory,day):
    return Path(directory)/"supplemental"/f"PRELIMINARY-leads-{day.isoformat()}.xlsx"


EXTRA_HEADERS = ["Source-reported eligibility","Source-reported pay","Source open-status evidence","Original platform link"]

def public_metadata(day):
    if os.getenv("JOBRADAR_PUBLIC_SEARCH_ENABLED") != "1":
        return {}
    try:
        if PUBLIC_MANIFEST.stat().st_size > 1000000:
            return {}
        data=json.loads(PUBLIC_MANIFEST.read_text(encoding="utf-8"))
        if not isinstance(data,dict) or data.get("day") != day.isoformat() or not isinstance(data.get("rows"),list):
            return {}
    except (OSError,ValueError,UnicodeError):
        return {}
    meta={}
    for row in data["rows"][:500]:
        if not isinstance(row,dict) or not isinstance(row.get("url"),str):
            continue
        def text_value(key):
            val=row.get(key)
            return val[:1000] if isinstance(val,str) and val.strip() and not val.lstrip().startswith(("=","+","-","@")) else "Not confirmed"
        original=row.get("original_url","")
        original=original if isinstance(original,str) and public_url_ok(original,row.get("platform")) else ""
        meta[row["url"]]=(text_value("eligibility"),text_value("pay"),text_value("open_evidence"),original or "Not confirmed")
    return meta

def workbook_values(day,rows):
    meta=public_metadata(day)
    return [tuple(HEADERS+EXTRA_HEADERS)]+[tuple(str(r[k]) for k in HEADERS)+meta.get(r["url"],("Not confirmed",)*4) for r in rows]

def write_workbook(directory,day,rows):
    path=workbook_path(directory,day)
    path.parent.mkdir(parents=True,exist_ok=True)
    wb=Workbook()
    ws=wb.active
    ws.title="Fresh leads - unverified"
    ws.append(HEADERS+EXTRA_HEADERS)
    for row,values in zip(rows,workbook_values(day,rows)[1:]):
        ws.append(values)
        for cell in ws[ws.max_row]:
            # All public text, even formula-like strings, is literal.
            cell.data_type="s"
        ws.cell(ws.max_row,5).hyperlink=row["url"]
        ws.cell(ws.max_row,5).style="Hyperlink"
        if values[-1] != "Not confirmed":
            ws.cell(ws.max_row,len(values)).hyperlink=values[-1]
            ws.cell(ws.max_row,len(values)).style="Hyperlink"
    for cell in ws[1]:
        cell.fill=PatternFill("solid",fgColor="253B50")
        cell.font=Font(bold=True,color="FFFFFF")
        cell.alignment=Alignment(wrap_text=True)
    for i,width in enumerate([28,40,25,27,60,32,55,65,45,38,25,50,60],1):
        ws.column_dimensions[get_column_letter(i)].width=width
    ws.freeze_panes="A2"
    ws.auto_filter.ref=ws.dimensions
    ws.sheet_view.showGridLines=False
    wb.save(path)
    wb.close()
    validate_workbook(path,rows,day)
    return path

def validate_workbook(path,rows,day):
    wb=load_workbook(path,read_only=True,data_only=False)
    try:
        if wb.sheetnames != ["Fresh leads - unverified"]:
            raise ValueError("Unexpected preliminary workbook sheet")
        data=list(wb.active.values)
        expected=workbook_values(day,rows)
        if data != expected or any(c.data_type=="f" for row in wb.active.iter_rows() for c in row):
            raise ValueError("Preliminary workbook differs from validated lead data")
    finally:
        wb.close()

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
    if os.getenv('JOBRADAR_PUBLIC_SEARCH_ENABLED') == '1':
        for row in public_search_rows(day,inside,india_location,verified,out.values()):
            out.setdefault(row['identity'],row)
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
    write_workbook(directory,day,read(path))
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
        elif row["source"].startswith("Public search: "):
            ok=public_url_ok(row["url"],row["source"].removeprefix("Public search: "))
        else:
            ok=False
        if not ok:
            raise ValueError("Unexpected preliminary source")
        seen.add(row["identity"])
    return rows
