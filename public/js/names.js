// Nombres compartidos entre módulos. La app es "HMI"; el agente principal se llama como diga Hermes
// (display_name de su perfil) y main.js lo actualiza cuando llega del servidor.
export const APP_NAME = "HMI";
export const FALLBACK_NAME = "Aurora";
export const names = { main: "" };
export const mainName = () => names.main || FALLBACK_NAME;
