// Preloaded through NODE_OPTIONS. LibreChat only populates fetched tokenConfig for endpoints in
// FetchTokenConfig whose /models items carry context_length and string pricing fields. Register
// fetched Bifrost endpoints without static tokenConfig at runtime, and enrich Bifrost's
// /openai/v1/models responses with live context and pricing from /v1/models.
const { createRequire } = require("node:module");
const path = require("node:path");

const BIFROST_OPENAI_MODELS_SUFFIX = "/openai/v1/models";
const BIFROST_OPENAI_BASE = "http://bifrost.bifrost.svc.cluster.local:8080/openai/v1";
const CATALOG_TTL_MS = 60_000;
const FALLBACK_CONTEXT_LENGTH = 131_072;

function registerEndpoints(appConfig, FetchTokenConfig) {
  const custom = appConfig?.endpoints?.custom;
  if (!Array.isArray(custom)) return;
  for (const endpoint of custom) {
    if (
      !endpoint ||
      typeof endpoint.name !== "string" ||
      endpoint.tokenConfig != null ||
      !endpoint.models?.fetch ||
      typeof endpoint.baseURL !== "string" ||
      !endpoint.baseURL.startsWith(BIFROST_OPENAI_BASE)
    ) {
      continue;
    }
    const key = endpoint.name.toLowerCase();
    FetchTokenConfig[key] = key;
  }
}

function installBifrostContext({ axios, FetchTokenConfig, api, now = Date.now }) {
  if (api?.createAppConfigService) {
    const create = api.createAppConfigService;
    api.createAppConfigService = function (deps, ...rest) {
      const original = deps?.augmentConfig;
      return create.call(
        this,
        {
          ...deps,
          async augmentConfig(params) {
            const config = original ? await original(params) : params.appConfig;
            registerEndpoints(config, FetchTokenConfig);
            return config;
          },
        },
        ...rest,
      );
    };
  }

  const get = axios.get;
  let catalog = null;
  let catalogExpiresAt = 0;
  let catalogPromise = null;

  async function loadCatalog(openaiModelsUrl, config) {
    if (catalog && now() < catalogExpiresAt) return catalog;
    if (catalogPromise) return catalogPromise;
    const catalogUrl = `${openaiModelsUrl.slice(0, -BIFROST_OPENAI_MODELS_SUFFIX.length)}/v1/models`;
    const headers = {};
    if (config?.headers) {
      for (const [key, value] of Object.entries(config.headers)) {
        if (key.toLowerCase() === "authorization") headers[key] = value;
      }
    }
    catalogPromise = get
      .call(axios, catalogUrl, { ...config, headers })
      .then((res) => {
        const map = new Map();
        for (const item of res?.data?.data ?? []) {
          if (item && typeof item.id === "string") map.set(item.id, item);
        }
        catalog = map;
        catalogExpiresAt = now() + CATALOG_TTL_MS;
        return map;
      })
      .catch(() => new Map())
      .finally(() => {
        catalogPromise = null;
      });
    return catalogPromise;
  }

  axios.get = async function (url, config, ...rest) {
    const response = await get.call(this, url, config, ...rest);
    const provider = config?.headers?.["x-bf-model-provider"];
    if (
      typeof url === "string" &&
      url.endsWith(BIFROST_OPENAI_MODELS_SUFFIX) &&
      typeof provider === "string" &&
      provider !== "cloud" &&
      Array.isArray(response?.data?.data)
    ) {
      const metaMap = provider === "local" ? new Map() : await loadCatalog(url, config);
      response.data.data = response.data.data.map((model) => {
        if (!model || typeof model.id !== "string") return model;
        const meta = metaMap.get(model.id);
        const context_length =
          typeof model.context_length === "number"
            ? model.context_length
            : typeof meta?.context_length === "number"
              ? meta.context_length
              : typeof model.context_window === "number"
                ? model.context_window
                : FALLBACK_CONTEXT_LENGTH;
        const pricing = model.pricing ?? {
          prompt: meta?.pricing?.prompt != null ? String(meta.pricing.prompt) : "0",
          completion: meta?.pricing?.completion != null ? String(meta.pricing.completion) : "0",
        };
        return { ...model, context_length, pricing };
      });
    }
    return response;
  };
}

module.exports = { installBifrostContext, registerEndpoints };

// npm and its other helpers inherit NODE_OPTIONS but only the server fetches models.
if (path.resolve(process.argv[1] || "") === "/app/api/server/index.js") {
  const app = createRequire("/app/api/package.json");
  installBifrostContext({
    axios: app("axios"),
    FetchTokenConfig: app("librechat-data-provider").FetchTokenConfig,
    api: app("@librechat/api"),
  });
}
