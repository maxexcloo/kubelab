// Preloaded through NODE_OPTIONS. Bifrost returns each local Radiance model's live context_window
// on /openai/v1/models, while LibreChat only populates fetched tokenConfig for endpoints in
// FetchTokenConfig whose /models items carry OpenRouter's context_length and pricing fields.
// Adapt Bifrost's local model list so Local follows Radiance's max_model_len without static entries.
const { createRequire } = require("node:module");
const path = require("node:path");

function installLocalContext({ axios, FetchTokenConfig }) {
  FetchTokenConfig.local = "local";
  const get = axios.get;
  axios.get = async function (url, config, ...rest) {
    const response = await get.call(this, url, config, ...rest);
    if (
      typeof url === "string" &&
      url.endsWith("/openai/v1/models") &&
      config?.headers?.["x-bf-model-provider"] === "local" &&
      Array.isArray(response?.data?.data)
    ) {
      response.data.data = response.data.data.map((model) =>
        model &&
        typeof model.context_window === "number" &&
        model.context_length == null &&
        model.pricing == null
          ? {
              ...model,
              context_length: model.context_window,
              pricing: { prompt: "0", completion: "0" },
            }
          : model,
      );
    }
    return response;
  };
}

module.exports = { installLocalContext };

// npm and its other helpers inherit NODE_OPTIONS but only the server fetches models.
if (path.resolve(process.argv[1] || "") === "/app/api/server/index.js") {
  const app = createRequire("/app/api/package.json");
  installLocalContext({
    axios: app("axios"),
    FetchTokenConfig: app("librechat-data-provider").FetchTokenConfig,
  });
}
