const studioOrigins = document.currentScript.dataset.studioOrigins.split(" ");
const path = window.location.pathname + window.location.search + window.location.hash;

if (window.parent === window) {
  const studio = new URL("/images", studioOrigins[0]);
  studio.searchParams.set("reddit", path);
  window.location.replace(studio);
}

let linksPrepared = false;
// The front page, a subreddit, a user or a search, with any sort, as Studio lists them.
const listing =
  /^\/(?:(?:hot|new|top|rising|controversial|best)|r\/[\w+]+(?:\/(?:hot|new|top|rising|controversial))?|u(?:ser)?\/[\w-]+(?:\/(?:overview|submitted|comments))?|(?:r\/[\w+]+\/)?search)?\/?$/;

window.addEventListener("message", (event) => {
  if (!studioOrigins.includes(event.origin) || event.source !== window.parent) return;
  if (event.data?.type === "studio:scroll-top") {
    window.scrollTo({ top: 0, behavior: event.data.smooth ? "smooth" : "instant" });
    return;
  }
  if (event.data?.type === "studio:redlib:reload") {
    window.location.reload();
    return;
  }
  if (event.data?.type !== "studio:redlib:identify") return;
  // Older Studio releases still overlay their controls on the frame.
  const room = event.data.theme?.["browser-room"];
  if (typeof room === "string") document.body.style.paddingBottom = room;
  if (!linksPrepared) {
    linksPrepared = true;
    prepareLinks(event.data, event.origin);
  }
  const postId = window.location.pathname.match(
    /^\/(?:r\/\w+\/|u(?:ser)?\/[\w-]+\/)?comments\/([a-z0-9]+)(?:\/|$)/i,
  )?.[1];
  // Studio numbers the frame's history entries: a new page takes the number Studio offers and
  // keeps it in its entry, so Back and Forward report where they land.
  let entry = window.history.state?.studioEntry;
  const fresh = typeof entry !== "number" && typeof event.data.entry === "number";
  if (fresh) {
    entry = event.data.entry;
    window.history.replaceState({ ...window.history.state, studioEntry: entry }, "");
  }
  window.parent.postMessage(
    {
      type: "studio:redlib:post",
      postId: postId?.toLowerCase() ?? null,
      path,
      entry: entry ?? null,
      fresh,
      post: postId ? readPost() : null,
    },
    event.origin,
  );
});

// The post's title, author, subreddit and media, as paths on this site, for Studio to import.
function readPost() {
  const post = document.querySelector(".post.highlighted");
  if (!post) return null;
  const text = (selector) => post.querySelector(selector)?.textContent.trim() ?? "";
  const title = post.querySelector(".post_title")?.cloneNode(true);
  for (const flair of title?.querySelectorAll("a, .post_flair") ?? []) flair.remove();
  const media = [];
  for (const element of post.querySelectorAll(
    ".post_media_content > a.post_media_image, .gallery figure > a, video.post_media_video",
  )) {
    const video = element.matches("video");
    const path = video
      ? (element.querySelector('source[type="video/mp4"]')?.getAttribute("src") ??
        element.getAttribute("src"))
      : element.getAttribute("href");
    if (path && /^\/(?:img|packaged|preview|vid)\//.test(path))
      media.push({ kind: video ? "video" : "image", path });
  }
  return {
    title: title?.textContent.replace(/\s+/g, " ").trim() ?? "",
    author: text(".post_author").replace(/^u\//, ""),
    subreddit: text(".post_subreddit").replace(/^r\//, ""),
    media,
  };
}

// The first identify for this document arrives after its links have loaded. Studio lists Redlib's
// listings itself, so a link to one asks Studio to open it rather than following it here.
function prepareLinks({ site: standalone }, studio) {
  const site =
    typeof standalone === "string" && URL.canParse(standalone) ? new URL(standalone) : null;
  document.addEventListener("click", (event) => {
    const link = event.target.closest?.("a[href]");
    if (!link || link.origin !== window.location.origin) return;
    if (!listing.test(link.pathname)) return;
    event.preventDefault();
    window.parent.postMessage(
      { type: "studio:redlib:open", path: link.pathname + link.search },
      studio,
    );
  });
  for (const link of site?.protocol === "https:" ? document.querySelectorAll("a[href]") : []) {
    if (!URL.canParse(link.href)) continue;
    const href = new URL(link.href);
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
