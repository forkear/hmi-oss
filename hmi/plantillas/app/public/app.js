/** Pide algo a la API. Si sale mal, tira un Error con el mensaje para mostrar. */
export async function api(path, { method = "GET", body } = {}) {
  const r = await fetch(`/api${path}`, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) });
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (!r.ok) throw new Error(data?.error || `Error ${r.status}`);
  return data;
}
