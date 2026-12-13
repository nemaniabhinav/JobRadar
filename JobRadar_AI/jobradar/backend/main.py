def report(send=True):

    cutoff = datetime.now(IST)
    day = cutoff.date()

    path = REPORTS / f"JobRadar_{day}.xlsx"

    active_days = 30
    evidence_minutes = 30

    with LOCK, db() as c:

        rows = c.execute("""
            SELECT * FROM jobs
            WHERE last_seen >= now() - interval '24 hours'
               OR reported = %s
            ORDER BY first_seen DESC
        """, (day,)).fetchall()

        health_rows = c.execute("""
            SELECT * FROM health
            ORDER BY source
        """).fetchall()

        w = Workbook()
        w.remove(w.active)

        cols = [
            "company",
            "title",
            "location",
            "url",
            "source",
            "posted",
            "first_seen",
            "last_seen",
            "status",
            "publication_status",
            "verification_status"
        ]

        personal_cols = cols + [
            "india_eligibility",
            "match_score"
        ]

        healthy = {
            h["source"]: h["checked"]
            for h in health_rows
            if str(h["status"]).startswith("OK:")
            and h["checked"] >= cutoff - timedelta(
                minutes=evidence_minutes
            )
        }

        rejected = {}

        def reject(reason):
            rejected[reason] = rejected.get(reason, 0) + 1

        def publication_date(row):
            try:
                value = datetime.fromisoformat(
                    str(row.get("posted") or "").replace(
                        "Z", "+00:00"
                    )
                )

                if value.tzinfo is None or value > cutoff:
                    return None

                return value

            except (ValueError, TypeError):
                return None

        def is_fresher(title):
            return bool(re.search(
                r"\b(?:fresher|graduate|junior|"
                r"entry.level|new grad|associate|"
                r"trainee|apprentice)\b",
                title or "",
                re.I
            ))

        def is_ai_ml(title):
            return bool(re.search(
                r"\b(?:ai|ml|llm|nlp|genai)\b|"
                r"artificial intelligence|"
                r"machine learning|deep learning|"
                r"generative ai|computer vision|"
                r"data science|data scientist|"
                r"applied scientist|"
                r"research scientist",
                title or "",
                re.I
            ))

        def is_software(title):
            return bool(re.search(
                r"software|developer|frontend|"
                r"backend|full.stack|devops|"
                r"cloud engineer|platform engineer|"
                r"security engineer|data engineer|"
                r"site reliability",
                title or "",
                re.I
            ))

        def is_senior(title):
            return bool(re.search(
                r"\b(?:senior|staff|principal|"
                r"director|manager|lead|head|"
                r"sr|architect)\b",
                title or "",
                re.I
            ))

        unique = {}
        needs_review = []

        for original in rows:

            r = dict(original)

            if r["status"] != "Listed in official feed":
                reject("Not active in official feed")
                continue

            if (
                r["source"] not in healthy
                or r["last_seen"] < cutoff - timedelta(
                    minutes=evidence_minutes
                )
            ):
                reject("Source evidence not recent")
                continue

            key = canonical_url(r["url"])

            if key in unique:
                reject("Duplicate application URL")
                continue

            published = publication_date(r)

            if published is None:

                r["publication_status"] = (
                    "Publication date unverified"
                )

            elif published >= cutoff - timedelta(hours=24):

                r["publication_status"] = (
                    "Published within 24 hours"
                )

            elif published >= cutoff - timedelta(
                days=active_days
            ):

                r["publication_status"] = (
                    "Published within 30 days"
                )

            else:

                r["publication_status"] = (
                    "Published more than 30 days ago"
                )

            r["verification_status"] = (
                "Recently observed in ATS feed; "
                "application page not independently checked"
            )

            unique[key] = r

        active = [
            personal_match(r)
            for r in unique.values()
        ]

        # Verify application pages for fresh opportunities
        # and relevant India early-career candidates.
        # Other jobs retain an explicit feed-only status.

        candidates = [
            r for r in active
            if (
                r["publication_status"]
                == "Published within 24 hours"
                or r["personal_match"]
            )
        ]

        candidates.sort(
            key=lambda r: (
                r["personal_match"],
                r["match_score"]
            ),
            reverse=True
        )

        # Limit individual page checks to control runtime.
        max_checks = int(
            os.getenv("MAX_APPLICATION_CHECKS", "150")
        )

        candidates = candidates[:max(0, max_checks)]

        failed_urls = set()

        with ThreadPoolExecutor(max_workers=6) as pool:

            results = pool.map(
                application_available,
                [r["url"] for r in candidates]
            )

            for r, ok in zip(candidates, results):

                if ok:

                    r["verification_status"] = (
                        "ATS listing and application page reachable"
                    )

                else:

                    r["verification_status"] = (
                        "Application availability not confirmed"
                    )

                    failed_urls.add(
                        canonical_url(r["url"])
                    )

                    needs_review.append(r)

                    reject(
                        "Application availability not confirmed"
                    )

        active = [
            r for r in active
            if canonical_url(r["url"]) not in failed_urls
        ]

        fresh = [
            r for r in active
            if r["publication_status"]
            == "Published within 24 hours"
            and r["verification_status"]
            == "ATS listing and application page reachable"
            and (
                r["reported"] is None
                or r["reported"] == day
            )
        ]

        active_30 = [
            r for r in active
            if r["publication_status"] in (
                "Published within 24 hours",
                "Published within 30 days"
            )
        ]

        date_unverified = [
            r for r in active
            if r["publication_status"]
            == "Publication date unverified"
        ]

        internships = [
            r for r in active
            if internship_title(r["title"])
            and not is_senior(r["title"])
        ]

        india_jobs = [
            r for r in active
            if r["india_eligibility"]
            == "India listed in location"
        ]

        remote_india = [
            r for r in active
            if r["remote_india_candidate"]
        ]

        ai_ml = [
            r for r in active
            if is_ai_ml(r["title"])
        ]

        software = [
            r for r in active
            if is_software(r["title"])
        ]

        freshers = [
            r for r in active
            if is_fresher(r["title"])
            and not is_senior(r["title"])
        ]

        best_matches = sorted(
            [
                r for r in active
                if r["personal_match"]
                and r["verification_status"]
                == "ATS listing and application page reachable"
            ],
            key=lambda r: r["match_score"],
            reverse=True
        )

        india_internships = [
            r for r in internships
            if r["india_eligibility"]
            == "India listed in location"
        ]

        summary = [
            ("Report date", str(day)),
            ("Database records considered", len(rows)),
            ("Recently observed active listings", len(active)),
            ("Fresh jobs", len(fresh)),
            ("Active 30-day jobs", len(active_30)),
            ("Internships", len(internships)),
            ("India internships", len(india_internships)),
            ("India candidates", len(india_jobs)),
            ("Remote India candidates", len(remote_india)),
            ("AI ML DL jobs", len(ai_ml)),
            ("Software jobs", len(software)),
            ("Fresher candidates", len(freshers)),
            ("Best matches", len(best_matches)),
            ("Publication date unverified", len(date_unverified)),
            ("Application pages checked", len(candidates)),
            ("Application checks unsuccessful", len(needs_review)),
            ("Recently healthy sources", len(healthy)),
            ("Employer ownership", "Independent verification pending"),
            ("Eligibility", "Location and title evidence only"),
        ]

        sheet(
            w,
            "Dashboard",
            [
                {"metric": metric, "value": value}
                for metric, value in summary
            ],
            ["metric", "value"]
        )

        sheet(w, "New Jobs", fresh, personal_cols)

        sheet(
            w, "Active 30 Days",
            active_30, personal_cols
        )

        sheet(
            w, "Internships",
            internships, personal_cols
        )

        sheet(
            w, "India Internships",
            india_internships, personal_cols
        )

        sheet(
            w, "Best Matches",
            best_matches, personal_cols
        )

        sheet(
            w, "India Candidates",
            india_jobs, personal_cols
        )

        sheet(
            w, "Remote India Candidates",
            remote_india, personal_cols
        )

        sheet(
            w, "AI ML DL",
            ai_ml, personal_cols
        )

        sheet(
            w, "Software Jobs",
            software, personal_cols
        )

        sheet(
            w, "Fresher Jobs",
            freshers, personal_cols
        )

        sheet(
            w, "Date Unverified",
            date_unverified, personal_cols
        )

        sheet(
            w, "Needs Review",
            needs_review, personal_cols
        )

        sheet(
            w,
            "Rejection Summary",
            [
                {"status": reason, "count": count}
                for reason, count in sorted(
                    rejected.items()
                )
            ],
            ["status", "count"]
        )

        sheet(
            w,
            "Source Health",
            health_rows,
            ["source", "status", "checked"]
        )

        w.save(path)

        excel_content = path.read_bytes()

        with c.cursor() as cur:

            cur.executemany("""
                UPDATE jobs
                SET reported = %s
                WHERE id = %s
                AND reported IS NULL
            """, [
                (day, r["id"])
                for r in fresh
            ])

        c.execute("""
            INSERT INTO reports (
                day, path, content
            )
            VALUES (%s, %s, %s)
            ON CONFLICT(day)
            DO UPDATE SET
                path = excluded.path,
                content = excluded.content
        """, (
            day,
            str(path),
            excel_content
        ))

        print("========== JOBRADAR REPORT ==========")

        for metric, value in summary:
            print(f"{metric}: {value}")

        print(f"Excel saved: {path}")
        print(f"Excel size: {len(excel_content)} bytes")

    if send:
        deliver(day, path)

    return path


