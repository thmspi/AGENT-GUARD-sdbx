import { mergeConfig } from "vite";
import config from "../vite.config";
export default mergeConfig(config, {
  plugins: [
    {
      name: "local-chat-preview",
      configureServer(server) {
        server.middlewares.use((req, _res, next) => {
          if (req.url === "/" || req.url?.startsWith("/?"))
            req.url = "/local-preview/index.html";
          next();
        });
      },
    },
  ],
});
