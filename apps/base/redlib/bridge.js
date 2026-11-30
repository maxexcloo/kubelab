const studioOrigin = document.currentScript.dataset.studioOrigin;

window.addEventListener("message", (event) => {
  if (
    event.origin !== studioOrigin ||
    event.source !== window.parent ||
    event.data?.type !== "studio:redlib:identify"
  )
    return;
  const postId = window.location.pathname.match(
    /^\/(?:r\/\w+\/|u(?:ser)?\/\w+\/)?comments\/([a-z0-9]+)(?:\/|$)/i,
  )?.[1];
  window.parent.postMessage(
    { type: "studio:redlib:post", postId: postId?.toLowerCase() ?? null },
    studioOrigin,
  );
});
