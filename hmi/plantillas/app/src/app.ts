import { fileURLToPath } from "node:url";
import express, { type NextFunction, type Request, type Response } from "express";
import { db } from "./db.ts";

export const app = express();
app.use(express.json({ limit: "1mb" }));
app.use(express.static(fileURLToPath(new URL("../public", import.meta.url))));

app.get("/api/health", async (_req, res) => {
  await db.query("select 1");
  res.json({ ok: true });
});

// Las rutas nuevas van acá, antes de las dos de abajo.

app.use("/api", (_req, res) => { res.status(404).json({ error: "No existe" }); });

app.use((err: Error & { status?: number }, _req: Request, res: Response, _next: NextFunction) => {
  const status = err.status ?? 500;
  if (status >= 500) console.error(err);
  res.status(status).json({ error: status >= 500 ? "Algo salió mal" : err.message });
});
