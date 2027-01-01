// Lets this computer ask Cloudflare's decision model Clef (modules/clef-watch.nix).
// POST { state, questions } with the bearer token; answers { answers }.
const MODEL = "clef-2";
const MAX_BYTES = 32 * 1024;

async function sameToken(given, expected) {
  const hash = (text) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  const [a, b] = await Promise.all([hash(given), hash(expected)]);
  return crypto.subtle.timingSafeEqual(a, b);
}

const fail = (status, error) => Response.json({ error }, { status });

export default {
  async fetch(request, env) {
    const given = (request.headers.get("Authorization") ?? "").replace(/^Bearer /, "");
    if (!env.TOKEN || !(await sameToken(given, env.TOKEN))) return fail(401, "unauthorized");
    if (request.method !== "POST") return fail(405, "POST only");
    if (!(await env.LIMIT.limit({ key: "clef" })).success) return fail(429, "too many requests");

    const text = await request.text();
    if (text.length > MAX_BYTES) return fail(413, "too large");
    let body;
    try {
      body = JSON.parse(text);
    } catch {
      return fail(400, "not JSON");
    }
    if (!body?.state || !body?.questions) return fail(400, "state and questions are required");

    try {
      const { answers } = await env.AI.run(`@cf/cloudflare/${MODEL}`, {
        model: MODEL,
        state: body.state,
        questions: body.questions,
      });
      return Response.json({ answers });
    } catch (error) {
      console.error(error);
      return fail(502, "the model did not answer");
    }
  },
};
