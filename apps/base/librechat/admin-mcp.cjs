// Preloaded through NODE_OPTIONS. Grants ADMIN users access to every restricted Bifrost MCP
// server declared in librechat.yaml (chatMenu: false, customUserVars, Bifrost /mcp/ URL) with
// BIFROST_OWNER_API_KEY, replacing the manual ADMIN role override in the admin panel.
const { createRequire } = require("node:module");
const path = require("node:path");

const BIFROST_MCP_PREFIX = "http://bifrost.bifrost.svc.cluster.local:8080/mcp/";

function grantAdminMcp(appConfig, role, ownerKey) {
  if (role !== "ADMIN" || !ownerKey || !appConfig?.mcpConfig) {
    return appConfig;
  }
  let changed = false;
  const mcpConfig = { ...appConfig.mcpConfig };
  for (const [name, server] of Object.entries(appConfig.mcpConfig)) {
    if (
      !server ||
      server.chatMenu !== false ||
      typeof server.url !== "string" ||
      !server.url.startsWith(BIFROST_MCP_PREFIX) ||
      !server.customUserVars ||
      typeof server.customUserVars !== "object" ||
      Object.keys(server.customUserVars).length === 0
    ) {
      continue;
    }
    const updated = {
      ...server,
      chatMenu: true,
      headers: { ...server.headers, "x-bf-vk": ownerKey },
    };
    delete updated.customUserVars;
    mcpConfig[name] = updated;
    changed = true;
  }
  return changed ? { ...appConfig, mcpConfig } : appConfig;
}

function installAdminMcp({ api, env = process.env }) {
  const create = api.createAppConfigService;
  api.createAppConfigService = function (deps, ...rest) {
    const original = deps?.augmentConfig;
    return create.call(
      this,
      {
        ...deps,
        async augmentConfig(params) {
          const config = original ? await original(params) : params.appConfig;
          return grantAdminMcp(config, params.options?.role, env.BIFROST_OWNER_API_KEY);
        },
      },
      ...rest,
    );
  };
}

module.exports = { grantAdminMcp, installAdminMcp };

// npm and its other helpers inherit NODE_OPTIONS but only the server serves config.
if (path.resolve(process.argv[1] || "") === "/app/api/server/index.js") {
  const app = createRequire("/app/api/package.json");
  installAdminMcp({ api: app("@librechat/api") });
}
