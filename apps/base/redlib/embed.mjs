import { readFileSync } from "node:fs";
import { createServer, request } from "node:http";

const upstream = new URL(process.env.REDLIB_UPSTREAM);
const studioOrigins = [process.env.STUDIO_ORIGIN, process.env.STUDIO_ALIAS_ORIGIN]
  .map((value) => new URL(value).origin)
  .join(" ");
const assets = new Map([
  ["/_studio/redlib.css", ["text/css", readFileSync(new URL("./bridge.css", import.meta.url))]],
  [
    "/_studio/redlib.js",
    ["text/javascript", readFileSync(new URL("./bridge.js", import.meta.url))],
  ],
]);
const head = `<link rel="stylesheet" href="/_studio/redlib.css"><script src="/_studio/redlib.js" data-studio-origins="${studioOrigins}"></script>`;
const framePolicy = `frame-ancestors ${studioOrigins}`;
const pageLimit = 5 * 1024 * 1024;

function localPath(value, base) {
  const url = new URL(value, base);
  if (url.origin !== upstream.origin || url.pathname.startsWith("//")) return null;
  return url.pathname + url.search + url.hash;
}

const server = createServer(async (req, res) => {
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("Content-Security-Policy", framePolicy);
  res.setHeader("Referrer-Policy", "no-referrer");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.setHeader("X-Robots-Tag", "noindex, nofollow");

  const reply = (status, body) => {
    res.writeHead(status, { "Content-Type": "text/plain; charset=utf-8" });
    res.end(body);
  };
  const failed = () => {
    if (res.destroyed) return;
    if (res.headersSent) res.destroy();
    else reply(502, "Redlib is unavailable.");
  };
  if (req.method !== "GET" && req.method !== "HEAD") return reply(405, "Method not allowed.");
  if (req.url === "/_studio/health") return reply(200, "OK");
  const asset = assets.get(req.url);
  if (asset) {
    res.writeHead(200, { "Content-Type": `${asset[0]}; charset=utf-8` });
    return res.end(req.method === "HEAD" ? undefined : asset[1]);
  }
  let path;
  try {
    path = req.url.startsWith("/") && localPath(req.url, upstream);
  } catch {
    return reply(400, "Invalid Redlib path.");
  }
  if (!path) return reply(400, "Invalid Redlib path.");

  const headers = { "Accept-Encoding": "identity" };
  if (req.headers.range) headers.Range = req.headers.range;
  const url = new URL(path, upstream);
  const proxy = request(url, { method: req.method, headers, timeout: 30_000 }, async (response) => {
    try {
      const incoming = response.headers;
      // The public original can be available when Reddit refuses its generated preview.
      const original = /^\/preview\/pre\/([a-z0-9]+\.(?:avif|gif|jpe?g|png|webp))$/i.exec(
        url.pathname,
      )?.[1];
      if (
        original &&
        url.searchParams.get("format") !== "mp4" &&
        [403, 404].includes(response.statusCode)
      ) {
        response.resume();
        res.writeHead(307, { Location: `/img/${original}` });
        return res.end();
      }
      if (incoming.location) {
        const location = localPath(incoming.location, url);
        if (!location) {
          response.resume();
          return reply(502, "Redlib redirected outside this browser.");
        }
        res.setHeader("Location", location);
      }
      if (incoming["content-security-policy"]) {
        const policy = incoming["content-security-policy"];
        res.setHeader(
          "Content-Security-Policy",
          /\bframe-ancestors\b/i.test(policy)
            ? policy.replace(/\bframe-ancestors[^;,]*/gi, framePolicy)
            : `${policy}; ${framePolicy}`,
        );
      }
      if (!incoming["content-type"]?.startsWith("text/html")) {
        for (const name of [
          "accept-ranges",
          "content-encoding",
          "content-length",
          "content-range",
          "content-type",
        ])
          if (incoming[name]) res.setHeader(name, incoming[name]);
        // Pages stay uncached; Redlib's files and media keep a day where Redlib sets nothing.
        if ([200, 206].includes(response.statusCode))
          res.setHeader("Cache-Control", incoming["cache-control"] ?? "private, max-age=86400");
        res.writeHead(response.statusCode);
        response.on("error", failed);
        return response.pipe(res);
      }
      if (req.method === "HEAD") {
        response.resume();
        res.writeHead(response.statusCode, { "Content-Type": incoming["content-type"] });
        return res.end();
      }
      const chunks = [];
      let bytes = 0;
      for await (const chunk of response) {
        bytes += chunk.length;
        if (bytes > pageLimit) throw new Error("Redlib page too large.");
        chunks.push(chunk);
      }
      if (incoming["content-encoding"] && incoming["content-encoding"] !== "identity")
        throw new Error();
      const html = Buffer.concat(chunks).toString();
      res.writeHead(response.statusCode, { "Content-Type": incoming["content-type"] });
      res.end(html.replace("</head>", `${head}</head>`));
    } catch {
      response.destroy();
      failed();
    }
  });
  proxy.on("error", failed);
  proxy.on("timeout", () => proxy.destroy());
  res.on("close", () => proxy.destroy());
  proxy.end();
});

server.listen(Number(process.env.PORT), "0.0.0.0");
