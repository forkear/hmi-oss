/** Suma a una clase los métodos de otra: así una pantalla larga se reparte en varios archivos. */
export function mix(Target, Part) {
  for (const k of Object.getOwnPropertyNames(Part.prototype)) {
    if (k !== "constructor") Object.defineProperty(Target.prototype, k, Object.getOwnPropertyDescriptor(Part.prototype, k));
  }
}
