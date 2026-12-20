// Preloaded through NODE_OPTIONS. Studio frames LibreChat edge to edge, so a framed page keeps its
// scrolling to itself: nothing chains or bounces out to Studio, a thread lands on its newest
// message by scrolling only its own list (WebKit carries scrollIntoView on to the framing page),
// and Studio's top tap (`studio:scroll-top`) returns the list in view to its top.
const fs = require("node:fs");
const path = require("node:path");

function framed() {
  if (window.parent === window) return;
  const style = document.createElement("style");
  style.textContent = "html,body{overscroll-behavior:none}";
  document.head.append(style);
  const scroller = (element) => {
    for (let node = element; node; node = node.parentElement) {
      const { overflowY } = getComputedStyle(node);
      if (/auto|scroll/.test(overflowY) && node.scrollHeight > node.clientHeight) return node;
    }
  };
  const scrollIntoView = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = function (options) {
    if (this.id !== "messages-end") return scrollIntoView.call(this, options);
    const behavior = options?.behavior === "smooth" ? "smooth" : "instant";
    const list = scroller(this);
    list?.scrollTo({ top: list.scrollHeight, behavior });
  };
  let studioOrigin;
  const reportPage = () => {
    if (studioOrigin)
      window.parent.postMessage(
        { type: "studio:chat:page", path: location.pathname },
        studioOrigin,
      );
  };
  (window.navigation ?? window).addEventListener(
    window.navigation ? "currententrychange" : "popstate",
    reportPage,
  );
  addEventListener("message", ({ source, origin, data }) => {
    if (source !== window.parent) return;
    if (data?.type === "studio:chat:identify") {
      studioOrigin = origin;
      reportPage();
    } else if (data?.type === "studio:scroll-top") {
      const shown = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
      scroller(shown)?.scrollTo({ top: 0, behavior: data.smooth ? "smooth" : "instant" });
    }
  });
}

// npm and its other helpers inherit NODE_OPTIONS but only the server serves the page.
if (path.resolve(process.argv[1] || "") === "/app/api/server/index.js") {
  const index = "/app/client/dist/index.html";
  const { readFileSync } = fs;
  fs.readFileSync = function (file, ...rest) {
    const content = readFileSync.call(this, file, ...rest);
    return file === index && typeof content === "string"
      ? content.replace("</head>", `<script>(${framed})()</script></head>`)
      : content;
  };
}
