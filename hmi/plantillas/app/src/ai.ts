// La inteligencia artificial de HMI: entender texto y fotos, pasar voz a texto y hablar. Usala solo si la aplicación la necesita.
// Contesta el modelo que HMI tenga hoy; puede no haber ninguno: todas lanzan AIError, y la aplicación tiene que seguir sin esto.

export class AIError extends Error {
  readonly code: string;
  readonly status: number;
  constructor(message: string, code: string, status = 503) { super(message); this.code = code; this.status = status; }
}

// Las pruebas no llaman al modelo: levantan uno de mentira y ponen su dirección en AI_BASE_URL_TEST.
const base = () => (process.env.NODE_ENV === "test" ? process.env.AI_BASE_URL_TEST : process.env.AI_BASE_URL);

async function call(path: string, body?: BodyInit, type?: string): Promise<Response> {
  const url = base();
  if (!url) throw new AIError("No hay inteligencia artificial conectada", "apagada");
  let r: Response;
  try {
    r = await fetch(`${url}/${path}`, {
      method: body === undefined ? "GET" : "POST", body, signal: AbortSignal.timeout(280_000),
      headers: { authorization: `Bearer ${process.env.AI_API_KEY ?? ""}`, ...(type ? { "content-type": type } : {}) },
    });
  } catch { throw new AIError("La inteligencia artificial no contesta", "sin_hmi"); }
  if (!r.ok) {
    const e = ((await r.json().catch(() => ({}))) as { error?: { message?: string; code?: string } }).error;
    throw new AIError(e?.message ?? "La inteligencia artificial no contesta", e?.code ?? "error", r.status);
  }
  return r;
}

export type Photo = { data: Uint8Array; type: string };                 // JPEG, PNG o WebP
type Ask = { system?: string; photos?: Photo[]; maxTokens?: number };

/** Una pregunta, con fotos si hace falta. Devuelve el texto. */
export async function ask(prompt: string, o: Ask = {}): Promise<string> { return complete(prompt, o); }

/** Lo mismo, pero devuelve datos con la forma de `schema` (JSON Schema). Igual revisalos: el modelo se puede equivocar.
 *  Un monto o una cantidad va como `{ type: ["number", "null"] }`, nunca como texto: sale con signos de más. */
export async function askJson<T>(prompt: string, schema: object, o: Ask = {}): Promise<T> {
  const text = await complete(prompt, o, { type: "json_schema", json_schema: { name: "datos", strict: true, schema } });
  try { return JSON.parse(text.replace(/^```(?:json)?\s*|\s*```$/g, "")) as T; }
  catch { throw new AIError("La respuesta no se pudo entender: probá de nuevo", "respuesta", 502); }
}

async function complete(prompt: string, o: Ask, format?: object): Promise<string> {
  const photos = (o.photos ?? []).map((p) => ({ type: "image_url", image_url: { url: `data:${p.type};base64,${Buffer.from(p.data).toString("base64")}` } }));
  const r = await call("chat/completions", JSON.stringify({
    model: photos.length ? "vision" : "texto", max_tokens: o.maxTokens ?? 1024, temperature: 0.2, ...(format ? { response_format: format } : {}),
    messages: [...(o.system ? [{ role: "system", content: o.system }] : []), { role: "user", content: photos.length ? [{ type: "text", text: prompt }, ...photos] : prompt }],
  }), "application/json");
  const d = (await r.json()) as { choices?: { message?: { content?: string } }[] };
  const text = d.choices?.[0]?.message?.content?.trim();
  if (!text) throw new AIError("La inteligencia artificial no dio una respuesta", "respuesta", 502);
  return text;
}

/** Voz a texto. `name` con su extensión: nota.webm, nota.m4a, nota.mp3, nota.wav… */
export async function transcribe(audio: Uint8Array, name: string): Promise<string> {
  const f = new FormData();
  f.append("model", "escucha");
  f.append("file", new Blob([Buffer.from(audio)]), name);
  return ((await (await call("audio/transcriptions", f)).json()) as { text: string }).text;
}

/** Texto a voz: el audio y su tipo, para mandárselo al navegador. */
export async function speak(text: string): Promise<{ data: Buffer; type: string }> {
  const r = await call("audio/speech", JSON.stringify({ model: "voz", input: text }), "application/json");
  return { data: Buffer.from(await r.arrayBuffer()), type: r.headers.get("content-type") ?? "audio/wav" };
}

/** Qué hay ahora, para no ofrecer en la pantalla algo que no va a andar. */
export async function available(): Promise<{ text: boolean; vision: boolean; transcribe: boolean; speak: boolean }> {
  const ids = await call("models").then((r) => r.json()).then((d) => (d as { data: { id: string }[] }).data.map((m) => m.id), () => [] as string[]);
  return { text: ids.includes("texto"), vision: ids.includes("vision"), transcribe: ids.includes("escucha"), speak: ids.includes("voz") };
}
