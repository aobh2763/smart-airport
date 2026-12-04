import { defineConfig, type Plugin } from "vite";
import { mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

// Outil de développement uniquement : la page peut enregistrer une capture de la scène dans
// public/help/<nom>.jpg (illustrations du manuel). Absent du build de production.
function saveShots(): Plugin {
  return {
    name: "save-help-shots",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use("/__shot", (req, res) => {
        const name = new URL(req.url ?? "", "http://x").searchParams.get("name") ?? "";
        if (req.method !== "POST" || !/^[a-z0-9-]{1,40}$/.test(name)) { res.statusCode = 400; res.end("bad request"); return; }
        const chunks: Buffer[] = [];
        req.on("data", (c: Buffer) => chunks.push(c));
        req.on("end", () => {
          const data = Buffer.concat(chunks).toString().replace(/^data:image\/\w+;base64,/, "");
          const dir = resolve(__dirname, "public/help");
          mkdirSync(dir, { recursive: true });
          writeFileSync(resolve(dir, `${name}.jpg`), Buffer.from(data, "base64"));
          res.end("ok");
        });
      });
    },
  };
}

export default defineConfig({
  plugins: [saveShots()],
  // le front importe les fichiers JSON partagés avec le backend (../data, ../ai/model.json)
  server: { host: "127.0.0.1", port: 5173, fs: { allow: [".."] } },
  build: { target: "es2022", chunkSizeWarningLimit: 900 },
  test: { include: ["src/tests/**/*.test.ts"], environment: "node" },
} as any);
