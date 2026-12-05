const studioOrigins = document.currentScript.dataset.studioOrigins.split(" ");
const path = window.location.pathname + window.location.search + window.location.hash;

if (window.parent === window) {
  const studio = new URL("/images", studioOrigins[0]);
  studio.searchParams.set("redlib", path);
  window.location.replace(studio);
}

let linksPrepared = false;

window.addEventListener("message", (event) => {
  if (!studioOrigins.includes(event.origin) || event.source !== window.parent) return;
  if (event.data?.type === "studio:scroll-top") {
    window.scrollTo({ top: 0, behavior: event.data.smooth ? "smooth" : "instant" });
    return;
  }
  if (event.data?.type !== "studio:redlib:identify") return;
  // Older Studio releases still overlay their controls on the frame.
  const room = event.data.theme?.["browser-room"];
  if (typeof room === "string") document.body.style.paddingBottom = room;
  if (!linksPrepared) {
    linksPrepared = true;
    prepareLinks(event.data);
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

// The first identify for this document arrives after its links have loaded.
function prepareLinks({ views, site: standalone }) {
  const site =
    typeof standalone === "string" && URL.canParse(standalone) ? new URL(standalone) : null;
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
}
