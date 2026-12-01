import { NextRequest, NextResponse } from "next/server";

// Server-side proxy to the FastAPI admin endpoints. The admin token stays on the server and is
// never shipped to the browser. Public webhooks (/hooks/*) are deliberately not proxied: senders
// call the API directly and sign their requests.
const API_URL = process.env.API_URL ?? "http://localhost:8000";
const ALLOWED = new Set(["health", "workflows", "runs", "stats", "outbox"]);

type Params = { params: Promise<{ path: string[] }> };

async function proxy(req: NextRequest, { params }: Params) {
  const { path } = await params;
  if (!ALLOWED.has(path[0])) {
    return NextResponse.json({ detail: "not found" }, { status: 404 });
  }
  const url = new URL(`${API_URL}/${path.map(encodeURIComponent).join("/")}`);
  url.search = req.nextUrl.search;

  try {
    const res = await fetch(url, {
      method: req.method,
      headers: {
        "content-type": "application/json",
        "x-admin-token": process.env.ADMIN_TOKEN ?? "",
      },
      body: req.method === "GET" ? undefined : await req.text(),
      cache: "no-store",
    });
    return new NextResponse(await res.text(), {
      status: res.status,
      headers: { "content-type": res.headers.get("content-type") ?? "application/json" },
    });
  } catch {
    return NextResponse.json({ detail: `API not reachable at ${API_URL}` }, { status: 502 });
  }
}

export { proxy as GET, proxy as POST };
