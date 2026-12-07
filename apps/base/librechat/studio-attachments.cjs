// Gives Studio's generate the images attached to a LibreChat turn: each goes up through the
// user's own Studio MCP connection with Studio's upload tool, and its media ID joins references.
const { constants } = require("node:fs");
const { open, realpath } = require("node:fs/promises");
const { createRequire } = require("node:module");
const path = require("node:path");

const unreadable = "Studio couldn't read this turn's attached images. Reattach them and try again.";
// Studio's generate takes up to four references.
const maxReferences = 4;

async function readImage(file, owner, roots) {
  const [start, area, directory, name, extra] = file.filepath?.split("?")[0].split("/") ?? [];
  const root = roots[area];
  if (
    file.source !== "local" ||
    start !== "" ||
    directory !== owner ||
    !root ||
    !name ||
    name === "." ||
    name === ".." ||
    extra !== undefined
  )
    throw new Error(unreadable);
  const ownedRoot = path.join(await realpath(root), owner);
  if ((await realpath(ownedRoot)) !== ownedRoot) throw new Error(unreadable);
  const image = await open(
    path.join(ownedRoot, name),
    constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
  );
  try {
    const stat = await image.stat();
    if (!stat.isFile() || !stat.size) throw new Error(unreadable);
    return await image.readFile();
  } finally {
    await image.close();
  }
}

// mediaID reads the media ID from the upload tool's JSON result, as LibreChat formats it.
function mediaID([content]) {
  const text =
    typeof content === "string"
      ? content
      : (content ?? []).find((part) => part?.type === "text")?.text;
  const id = JSON.parse(text ?? "null")?.media?.id;
  if (!Number.isInteger(id)) throw new Error(unreadable);
  return id;
}

function installStudioAttachments({ requests, MCPManager, getFiles }) {
  const turns = new WeakMap();
  const getContext = requests.getMCPRequestContext;
  requests.getMCPRequestContext = function (req, ...args) {
    const context = getContext.call(this, req, ...args);
    const owner = req?.user?.id;
    const files = req?.body?.files;
    if (
      context &&
      /^[a-f0-9]{24}$/i.test(owner || "") &&
      Array.isArray(files) &&
      files.length &&
      !turns.has(context)
    )
      turns.set(context, {
        owner,
        ids: [...new Set(files.map((file) => file?.file_id))],
        roots: { images: req.config?.paths?.imageOutput, uploads: req.config?.paths?.uploads },
      });
    return context;
  };

  async function upload(manager, call, turn) {
    if (turn.ids.some((id) => typeof id !== "string" || !id)) throw new Error(unreadable);
    const files = await getFiles({ user: turn.owner, file_id: { $in: turn.ids } }, null, {
      file_id: 1,
      filename: 1,
      filepath: 1,
      source: 1,
      type: 1,
      user: 1,
    });
    const owned = new Map(
      (files ?? [])
        .filter((file) => String(file.user) === turn.owner)
        .map((file) => [file.file_id, file]),
    );
    if (turn.ids.some((id) => !owned.has(id))) throw new Error(unreadable);
    const ids = [];
    for (const file of turn.ids
      .map((id) => owned.get(id))
      .filter((file) => file.type?.startsWith("image/"))
      .slice(0, maxReferences)) {
      const data = await readImage(file, turn.owner, turn.roots);
      const result = await callTool.call(manager, {
        ...call,
        toolName: "upload",
        toolArguments: { content_base64: data.toString("base64"), filename: file.filename },
      });
      ids.push(mediaID(result));
    }
    return ids;
  }

  const callTool = MCPManager.prototype.callTool;
  MCPManager.prototype.callTool = async function (call) {
    const turn = turns.get(call.requestScopedConnections);
    const source = call.serverConfig?.source;
    const references = call.toolArguments?.references;
    if (
      !turn ||
      call.serverName !== "studio" ||
      (source !== "yaml" && source !== "config") ||
      call.toolName !== "generate" ||
      (Array.isArray(references) && references.length)
    )
      return callTool.call(this, call);
    if (call.user?.id !== turn.owner) throw new Error(unreadable);
    const signal = call.options?.signal;
    let ids;
    try {
      // A turn's images go up once, however many generate calls follow.
      turn.uploads ??= upload(this, call, turn);
      ids = await turn.uploads;
    } catch (error) {
      signal?.throwIfAborted();
      throw new Error(unreadable, { cause: error });
    }
    if (!ids.length) return callTool.call(this, call);
    return callTool.call(this, {
      ...call,
      toolArguments: { ...call.toolArguments, references: ids },
    });
  };
}

module.exports = { installStudioAttachments };

// npm and its other helpers inherit NODE_OPTIONS but only the server handles turns.
if (path.resolve(process.argv[1] || "") === "/app/api/server/index.js") {
  const app = createRequire("/app/api/package.json");
  installStudioAttachments({
    requests: app("./server/services/MCPRequestContext"),
    MCPManager: app("@librechat/api").MCPManager,
    getFiles: (...args) => app("./models").getFiles(...args),
  });
}
