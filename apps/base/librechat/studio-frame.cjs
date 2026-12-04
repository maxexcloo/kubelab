// Preloaded through NODE_OPTIONS. Studio frames LibreChat edge to edge, so a framed page keeps its
// scrolling to itself: nothing chains or bounces out to Studio, a thread lands on its newest
// message by scrolling only its own list (WebKit carries scrollIntoView on to the framing page),
// and Studio's top tap (`studio:scroll-top`) returns the list in view to its top.
const fs = require("node:fs");

function framed() {
  if (window.parent === window) return;
  const ios =
    /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  if (navigator.standalone === true || (ios && matchMedia("(display-mode: standalone)").matches)) {
    // A frame's SPA pushes also add entries to the Home Screen app's browser history.
    const replace = history.replaceState.bind(history);
    const current = () => ({ state: history.state, url: location.href });
    const entries = [current()];
    let position = 0;
    history.replaceState = (state, unused, url) => {
      replace(state, unused, url);
      entries[position] = current();
    };
    history.pushState = (state, unused, url) => {
      replace(state, unused, url);
      position += 1;
      entries.splice(position, entries.length - position, current());
    };
    const go = history.go.bind(history);
    history.go = (delta = 0) => {
      if (!delta) return go(0);
      setTimeout(() => {
        const next = position + delta;
        const entry = entries[next];
        if (!entry) return;
        replace(entry.state, "", entry.url);
        position = next;
        dispatchEvent(new PopStateEvent("popstate", { state: history.state }));
      });
    };
    history.back = () => history.go(-1);
    history.forward = () => history.go(1);
  }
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
  addEventListener("message", ({ source, data }) => {
    if (source !== window.parent || data?.type !== "studio:scroll-top") return;
    const shown = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
    scroller(shown)?.scrollTo({ top: 0, behavior: "smooth" });
  });
}

const index = "/app/client/dist/index.html";
const { readFileSync } = fs;
fs.readFileSync = function (file, ...rest) {
  const content = readFileSync.call(this, file, ...rest);
  return file === index && typeof content === "string"
    ? content.replace("</head>", `<script>(${framed})()</script></head>`)
    : content;
};
