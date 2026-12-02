const studioOrigins = document.currentScript.dataset.studioOrigins.split(" ");
const path = window.location.pathname + window.location.search + window.location.hash;

if (window.parent === window) {
  const studio = new URL("/images", studioOrigins[0]);
  studio.searchParams.set("redlib", path);
  window.location.replace(studio);
}

window.addEventListener("message", (event) => {
  if (
    !studioOrigins.includes(event.origin) ||
    event.source !== window.parent ||
    event.data?.type !== "studio:redlib:identify"
  )
    return;
  const site =
    typeof event.data.site === "string" && URL.canParse(event.data.site)
      ? new URL(event.data.site)
      : null;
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
