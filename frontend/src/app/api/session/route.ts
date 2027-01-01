import { currentAccount } from "@/lib/session";

// The browser checks its rendered view against the account behind the HttpOnly cookie.
export async function GET() {
  const account = await currentAccount();
  return Response.json(account ?? null, {
    status: account ? 200 : 401,
    headers: { "Cache-Control": "private, no-store" },
  });
}
