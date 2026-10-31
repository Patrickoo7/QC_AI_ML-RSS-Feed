// Optional "Read here" fetcher for the briefing site, as a free Cloudflare Worker.
//
// GET /?url=<article URL>  ->  the article's main text as simple markdown
// (## headings, - list items, paragraphs). Only pages on ALLOWED_ORIGIN may call it.
// Nothing is stored; each request fetches the article live.

const ALLOWED_ORIGIN = "https://patrickoo7.github.io";
const SKIP = "script, style, noscript, nav, header, footer, aside, form, svg, button, figure";

export default {
  async fetch(request) {
    const origin = request.headers.get("Origin") || "";
    const cors = {
      "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
      "Access-Control-Allow-Methods": "GET, OPTIONS",
      "Vary": "Origin",
    };
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    if (origin !== ALLOWED_ORIGIN) return new Response("Forbidden", { status: 403, headers: cors });

    let target;
    try {
      target = new URL(new URL(request.url).searchParams.get("url") || "");
    } catch {
      return new Response("Missing or bad ?url=", { status: 400, headers: cors });
    }
    if (!/^https?:$/.test(target.protocol) || /^(localhost|127\.|10\.|192\.168\.|\[)/.test(target.hostname)) {
      return new Response("URL not allowed", { status: 400, headers: cors });
    }

    const page = await fetch(target, {
      headers: { "User-Agent": "Mozilla/5.0 (compatible; BriefingReader/1.0)", "Accept": "text/html" },
      redirect: "follow",
      cf: { cacheTtl: 3600, cacheEverything: true },
    });
    if (!page.ok) return new Response(`Upstream HTTP ${page.status}`, { status: 502, headers: cors });

    // Collect headings, paragraphs and list items, skipping page chrome.
    const blocks = [];
    let skipDepth = 0;
    let current = null;
    const open = prefix => el => {
      if (skipDepth) return;
      current = { prefix, text: "" };
      el.onEndTag(() => {
        const text = current?.text.replace(/\s+/g, " ").trim();
        if (text && text.length > 1) blocks.push(prefix + text);
        current = null;
      });
    };
    const rewriter = new HTMLRewriter()
      .on(SKIP, { element(el) { skipDepth++; el.onEndTag(() => { skipDepth--; }); } })
      .on("h1, h2, h3", { element: open("## ") })
      .on("p", { element: open("") })
      .on("li", { element: open("- ") })
      .on("h1, h2, h3, p, li", { text(chunk) { if (current && !skipDepth) current.text += chunk.text; } });
    await rewriter.transform(page).arrayBuffer();

    const body = blocks.join("\n\n")
      .replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"').replace(/&#39;|&#x27;|&rsquo;/g, "'").replace(/&nbsp;/g, " ");
    return new Response(body, { headers: { ...cors, "Content-Type": "text/markdown; charset=utf-8" } });
  },
};
