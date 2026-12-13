export const dynamic = 'force-dynamic';

async function proxy(req, { params }) {
  const { path } = await params;
  const p = path.join('/');

  if (!/^(jobs|health|reports|reports\/\d{4}-\d{2}-\d{2}|scan)$/.test(p)) {
    return new Response('Not found', { status: 404 });
  }

  const backend = (
    process.env.BACKEND_URL ||
    'http://backend:8000'
  ).replace(/\/+$/, '');

  if (p === 'scan' && !process.env.SCAN_API_TOKEN) {
    return new Response('Scan is not configured on this deployment', { status: 503 });
  }

  const target = new URL(`${backend}/${p}`);
  target.search = new URL(req.url).search;

  // Keep the scan credential server-side; never expose it to browser code.
  const headers = new Headers();
  if (p === 'scan' && req.method === 'POST' && process.env.SCAN_API_TOKEN) {
    headers.set('Authorization', 'Bearer ' + process.env.SCAN_API_TOKEN);
  }

  const r = await fetch(target, {
    method: req.method,
    headers,
    cache: 'no-store'
  });

  return new Response(r.body, {
    status: r.status,
    headers: r.headers
  });
}

export { proxy as GET, proxy as POST };
