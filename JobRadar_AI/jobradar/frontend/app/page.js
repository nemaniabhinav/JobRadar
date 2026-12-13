'use client';

import { useCallback, useEffect, useState } from 'react';

const PAGE_SIZE = 200;

export default function Home() {
  const [jobs, setJobs] = useState([]);
  const [hasMore, setHasMore] = useState(false);
  const [health, setHealth] = useState([]);
  const [reports, setReports] = useState([]);
  const [query, setQuery] = useState('');
  const [region, setRegion] = useState('all');
  const [role, setRole] = useState('all');
  const [message, setMessage] = useState('');
  const [loadingMore, setLoadingMore] = useState(false);

  const load = useCallback(async () => {
    try {
      const [jobResponse, healthResponse, reportResponse] = await Promise.all([
        fetch(`/api/jobs?limit=${PAGE_SIZE}&offset=0`, { cache: 'no-store' }),
        fetch('/api/health', { cache: 'no-store' }),
        fetch('/api/reports', { cache: 'no-store' })
      ]);
      if (!jobResponse.ok || !healthResponse.ok || !reportResponse.ok) {
        throw new Error('API unavailable');
      }
      const [jobRows, healthRows, reportRows] = await Promise.all([
        jobResponse.json(), healthResponse.json(), reportResponse.json()
      ]);
      setJobs(jobRows);
      setHasMore(jobRows.length === PAGE_SIZE);
      setHealth(healthRows);
      setReports(reportRows);
      setMessage('');
    } catch (error) {
      setMessage(error.message || 'Unable to load JobRadar');
    }
  }, []);

  const loadMore = async () => {
    if (loadingMore || !hasMore) return;
    setLoadingMore(true);
    try {
      const response = await fetch(
        `/api/jobs?limit=${PAGE_SIZE}&offset=${jobs.length}`,
        { cache: 'no-store' }
      );
      if (!response.ok) throw new Error('Unable to load more jobs');
      const rows = await response.json();
      setJobs(current => [...current, ...rows]);
      setHasMore(rows.length === PAGE_SIZE);
    } catch (error) {
      setMessage(error.message || 'Unable to load more jobs');
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    load();
    const timer = setInterval(load, 30000);
    return () => clearInterval(timer);
  }, [load]);

  const visibleJobs = jobs.filter(job => {
    const location = job.location || '';
    const title = job.title || '';
    const india = /india|bengaluru|bangalore|hyderabad|chennai|mumbai|pune|delhi|gurugram|gurgaon|noida|kolkata|ahmedabad|vijayawada|visakhapatnam/i.test(location);
    const remote = /remote/i.test(location);
    const matchesRegion =
      region === 'all' ||
      (region === 'india' && india) ||
      (region === 'remote' && remote) ||
      (region === 'both' && (india || remote));
    const matchesRole =
      role === 'all' ||
      (role === 'intern' && /\bintern(ship)?\b/i.test(title)) ||
      (role === 'entry' && /junior|graduate|entry.level|associate|new grad|fresher|trainee|apprentice/i.test(title)) ||
      (role === 'tech' && /software|developer|machine learning|artificial intelligence|\bai\b|\bml\b|data|devops|frontend|backend|full.stack/i.test(title));
    return matchesRegion && matchesRole &&
      JSON.stringify(job).toLowerCase().includes(query.toLowerCase());
  });

  return (
    <main>
      <header>
        <small>CAREER INTELLIGENCE / INDIA + REMOTE</small>
        <h1>JobRadar AI<span>.</span></h1>
        <p>Discover opportunities. Track new listings. Stay ahead.</p>
        <button onClick={async () => {
          const response = await fetch('/api/scan', { method: 'POST' });
          setMessage(response.ok ? 'Verified-source scan queued.' : 'Scan failed. Check server configuration.');
        }}>Run verified scan</button>{' '}
        <button onClick={load}>Refresh</button>
        <p role="status">{message}</p>
      </header>

      <section className="metrics">
        {[
          [jobs.length, 'Jobs loaded'],
          [health.length, 'Sources checked'],
          [reports.length, 'Daily reports']
        ].map(([value, label]) => (
          <article key={label}><strong>{value}</strong><p>{label}</p></article>
        ))}
      </section>

      <section>
        <h2>Opportunities</h2>
        <input
          placeholder="Search company, role or location"
          value={query}
          onChange={event => setQuery(event.target.value)}
        />
        <p>
          <label>Location: <select value={region} onChange={event => setRegion(event.target.value)}>
            <option value="all">All locations</option>
            <option value="india">India</option>
            <option value="remote">Remote (check eligibility)</option>
            <option value="both">India or remote</option>
          </select></label>{' '}
          <label>Role: <select value={role} onChange={event => setRole(event.target.value)}>
            <option value="all">All roles</option>
            <option value="intern">Internships</option>
            <option value="entry">Entry level / graduate</option>
            <option value="tech">AI / ML / software / data</option>
          </select></label>
        </p>
        <p>Showing {visibleJobs.length} matching jobs from {jobs.length} loaded.</p>
        <div className="scroll">
          <table>
            <thead><tr>
              {['Role', 'Company', 'Location', 'Source status', 'Apply'].map(label => <th key={label}>{label}</th>)}
            </tr></thead>
            <tbody>
              {visibleJobs.map(job => (
                <tr key={job.id}>
                  <td>{job.title}</td>
                  <td>{job.company}</td>
                  <td>{job.location}</td>
                  <td>{job.status}</td>
                  <td><a href={job.url} target="_blank" rel="noreferrer">Open listing ↗</a></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!jobs.length && <p>No collected jobs yet. Automatic employer discovery must confirm a source before it is scanned.</p>}
        {hasMore && <button onClick={loadMore} disabled={loadingMore}>
          {loadingMore ? 'Loading…' : 'Load more jobs'}
        </button>}
      </section>

      <section>
        <h2>Daily Excel reports · scans at 6 AM, 10 AM, 1 PM, 4 PM and 5:15 PM IST · report at 6 PM IST</h2>
        {reports.map(report => (
          <p key={report.day}>
            <a href={'/api/reports/' + report.day}>{report.day} — Download Excel</a>
            {' · '}{report.delivered ? 'Email sent' : 'Email not sent'}
          </p>
        ))}
      </section>

      <section>
        <h2>Source health</h2>
        {health.map(source => <p key={source.source}>{source.source} — {source.status}</p>)}
      </section>
    </main>
  );
}
