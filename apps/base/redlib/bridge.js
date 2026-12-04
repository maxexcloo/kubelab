const studioOrigins = document.currentScript.dataset.studioOrigins.split(" ");
const path = window.location.pathname + window.location.search + window.location.hash;

if (window.parent === window) {
  const studio = new URL("/images", studioOrigins[0]);
  studio.searchParams.set("redlib", path);
  window.location.replace(studio);
}

// Studio's colours and font (bridge.css applies them and hides Redlib's own chrome), kept from
// its last message so later pages open in them without a flash.
const root = document.documentElement;
let dressedFont = false;
function dress({ theme, font }) {
  if (!theme) return;
  root.dataset.studio = theme.scheme;
  for (const [name, value] of Object.entries(theme))
    root.style.setProperty(`--studio-${name}`, value);
  if (font && !dressedFont) {
    document.fonts.add(new FontFace("Studio", font, { weight: "100 900" }));
    dressedFont = true;
  }
}
try {
  const saved = JSON.parse(localStorage.getItem("studio-look"));
  if (saved) dress({ theme: saved.theme, font: saved.font && Uint8Array.fromBase64(saved.font) });
} catch {}

const singleEntry = window.parent !== window && window.name === "studio-redlib-single-entry";
let restoredScroll = false;
document.addEventListener("click", (event) => {
  if (
    !singleEntry ||
    event.defaultPrevented ||
    event.button !== 0 ||
    event.altKey ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey
  )
    return;
  const link = event.target instanceof Element && event.target.closest("a[href]");
  if (
    !(link instanceof HTMLAnchorElement) ||
    (link.target && link.target !== "_self") ||
    link.hasAttribute("download")
  )
    return;
  const url = new URL(link.href);
  if (url.origin !== location.origin) return;
  event.preventDefault();
  if (url.pathname === location.pathname && url.search === location.search) {
    if (url.hash !== location.hash) location.replace(url.href);
    return;
  }
  const target = {
    type: "studio:redlib:navigate",
    path: url.pathname + url.search + url.hash,
    from: location.pathname + location.search + location.hash,
    scroll: window.scrollY,
  };
  for (const origin of studioOrigins) window.parent.postMessage(target, origin);
});

window.addEventListener("message", (event) => {
  if (!studioOrigins.includes(event.origin) || event.source !== window.parent) return;
  if (event.data?.type === "studio:redlib:single-entry") {
    if (!restoredScroll && singleEntry && event.data.scroll > 0)
      window.scrollTo({ top: event.data.scroll, behavior: "instant" });
    restoredScroll = true;
    return;
  }
  if (event.data?.type === "studio:scroll-top") {
    window.scrollTo({ top: 0, behavior: event.data.smooth ? "smooth" : "instant" });
    return;
  }
  if (event.data?.type !== "studio:redlib:identify") return;
  // `views`: what follows a bare front page, subreddit or user path to open it in the account's
  // view for that kind of listing.
  const { theme, font, views } = event.data;
  if (theme) {
    dress({ theme, font });
    try {
      localStorage.setItem(
        "studio-look",
        JSON.stringify({ theme, font: font && new Uint8Array(font).toBase64() }),
      );
    } catch {}
  }
  const site =
    typeof event.data.site === "string" && URL.canParse(event.data.site)
      ? new URL(event.data.site)
      : null;
  for (const link of site?.protocol === "https:" ? document.querySelectorAll("a[href]") : []) {
    if (!URL.canParse(link.href)) continue;
    const href = new URL(link.href);
    const listing =
      views && href.origin === window.location.origin && !href.search
        ? /^(?:\/(r)\/[\w+]+|\/(u|user)\/[\w-]+(?:\/submitted)?)?\/?$/.exec(href.pathname)
        : null;
    if (listing) {
      const base = href.pathname.replace(/\/$/, "");
      link.href = listing[1]
        ? base + views.subreddit
        : listing[2]
          ? base + views.user
          : views.front;
    }
    if (
      site.origin !== window.location.origin &&
      href.origin === window.location.origin &&
      href.pathname === "/settings"
    ) {
      link.href = new URL("/settings", site).href;
      link.target = "_blank";
    } else if (
      ["http:", "https:"].includes(href.protocol) &&
      href.origin !== window.location.origin
    ) {
      link.target = "_blank";
    }
    if (link.target === "_blank") link.relList.add("noopener", "noreferrer");
  }
  const postId = window.location.pathname.match(
    /^\/(?:r\/\w+\/|u(?:ser)?\/[\w-]+\/)?comments\/([a-z0-9]+)(?:\/|$)/i,
  )?.[1];
  window.parent.postMessage(
    {
      type: "studio:redlib:post",
      postId: postId?.toLowerCase() ?? null,
      path,
    },
    event.origin,
  );
});
