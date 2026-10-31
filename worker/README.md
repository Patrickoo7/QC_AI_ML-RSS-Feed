# Optional: your own article reader (Cloudflare Worker, free)

"Read here" on the briefing page uses [Jina Reader](https://jina.ai/reader/) by default. It's free and needs no account. Set up this Worker only if Jina stops working for you, for example if articles keep showing "This site can't be shown here" or you hit its rate limit.

The Worker fetches the article you tapped, keeps the headings, paragraphs and lists, and returns them to the page. It stores nothing. Only your briefing site (`https://patrickoo7.github.io`) can use it.

## Setup (about 5 minutes, free plan)

1. Sign up at [dash.cloudflare.com](https://dash.cloudflare.com).
2. Go to **Workers & Pages → Create → Create Worker**, name it e.g. `briefing-reader`, then click **Deploy**.
3. Click **Edit code**, replace everything with the contents of [`reader.js`](reader.js), then click **Deploy**.
4. Copy the Worker's URL (e.g. `https://briefing-reader.<you>.workers.dev`).
5. In `feeds.yaml`, set:
   ```yaml
   reader:
     services: ["https://r.jina.ai/"]
     worker_url: "https://briefing-reader.<you>.workers.dev"
   ```
   The Worker is tried first, with Jina as a fallback. The change takes effect on the next run.

The free plan allows 100,000 requests a day, far more than one person's reading.
