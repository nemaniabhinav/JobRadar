export const dynamic = 'force-dynamic';

async function proxy(req, { params }) {
  const { path } = await params;
  const p = path.join('/');

  if (!/^(jobs|health|reports|reports\/\d{4}-\d{2}-\d{2}|scan)$/.test(p)) {
    return new Response('Not found', { status: 404 });
  }

  const backend = (
    process.env.BACKEND_URL ||
    'https://job-radar-jade-eight.vercel.app'
  ).replace(/\/+$/, '');

  const r = await fetch(`${backend}/${p}`, {
    method: req.method,
    cache: 'no-store'
  });

  return new Response(r.body, {
    status: r.status,
    headers: r.headers
  });
}

export { proxy as GET, proxy as POST };
