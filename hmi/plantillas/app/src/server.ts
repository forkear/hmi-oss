import { app } from "./app.ts";
import { migrate } from "./db.ts";

await migrate();
app.listen(Number(process.env.PORT ?? 3000), "127.0.0.1");
