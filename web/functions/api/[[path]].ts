// Cloudflare Pages Function: forwards every /api/* request to the API on Cloud Run.
//
// The UI and the API then share one origin (your *.pages.dev address), so the login cookie
// stays first-party and the browser never needs CORS. Set API_ORIGIN in the Pages project's
// settings to the Cloud Run URL, e.g. https://employexpress-api-abc123-el.a.run.app

type Env = { API_ORIGIN?: string }
type Context = { request: Request; env: Env }

export async function onRequest({ request, env }: Context): Promise<Response> {
  if (!env.API_ORIGIN) {
    return Response.json(
      { detail: 'API_ORIGIN is not set in the Cloudflare Pages settings' },
      { status: 500 },
    )
  }
  const incoming = new URL(request.url)
  const target = new URL(incoming.pathname + incoming.search, env.API_ORIGIN)

  const headers = new Headers(request.headers)
  headers.delete('host')
  headers.set('X-Forwarded-Host', incoming.host)
  headers.set('X-Forwarded-Proto', 'https')

  const hasBody = request.method !== 'GET' && request.method !== 'HEAD'
  const upstream = await fetch(target, {
    method: request.method,
    headers,
    body: hasBody ? await request.arrayBuffer() : undefined,
    redirect: 'manual',
  })
  // Passing the response through keeps Set-Cookie and the status as the API sent them.
  return new Response(upstream.body, upstream)
}
