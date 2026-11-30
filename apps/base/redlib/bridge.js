const studioOrigins = document.currentScript.dataset.studioOrigins.split(" ");

window.addEventListener("message", (event) => {
  if (
    !studioOrigins.includes(event.origin) ||
    event.source !== window.parent ||
    event.data?.type !== "studio:redlib:identify"
  )
    return;
  const postId = window.location.pathname.match(
    /^\/(?:r\/\w+\/|u(?:ser)?\/\w+\/)?comments\/([a-z0-9]+)(?:\/|$)/i,
  )?.[1];
  window.parent.postMessage(
    { type: "studio:redlib:post", postId: postId?.toLowerCase() ?? null },
    event.origin,
  );
});
