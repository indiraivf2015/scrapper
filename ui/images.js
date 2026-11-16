// Picking, checking and resizing an image before upload (profile photos, project images), and avatar nodes.

import { el } from "./common.js";

const TYPES = ["image/jpeg", "image/png", "image/webp"];
const MAX_BYTES = 5 * 1024 * 1024;
const MAX_SIDE = 512;

/** Let the user choose an image; resolves a data URL (resized to at most 512px) or null if cancelled. */
export function pickImage() {
  return new Promise((resolve, reject) => {
    const input = el("input", { type: "file", accept: TYPES.join(","), hidden: true });
    input.addEventListener("change", async () => {
      const file = input.files?.[0];
      input.remove();
      if (!file) return resolve(null);
      if (!TYPES.includes(file.type)) return reject(new Error("Choose a JPEG, PNG or WebP image."));
      if (file.size > MAX_BYTES) return reject(new Error("Images must be 5 MB or smaller."));
      try { resolve(await resize(file)); } catch { reject(new Error("That image couldn't be read.")); }
    });
    input.addEventListener("cancel", () => { input.remove(); resolve(null); });
    document.body.append(input);
    input.click();
  });
}

async function resize(file) {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = el("canvas", { width: Math.round(bitmap.width * scale), height: Math.round(bitmap.height * scale) });
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  const type = file.type === "image/png" ? "image/png" : "image/jpeg"; // keep transparency for PNG logos
  return canvas.toDataURL(type, 0.88);
}

const initials = (name) => (name || "?").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase() || "?";

/** A round (user) or rounded-square (project) avatar: the photo if there is one, else initials. */
export function avatar({ name, image, cls = "avatar", color = "" }) {
  const node = el("span", { class: `${cls}${color ? ` c-${color}` : ""}${image ? " has-image" : ""}`, "aria-hidden": "true" });
  if (image) {
    const img = el("img", { src: image, alt: "", loading: "lazy", referrerpolicy: "no-referrer" });
    img.addEventListener("error", () => { img.remove(); node.classList.remove("has-image"); node.textContent = initials(name); });
    node.append(img);
  } else {
    node.textContent = initials(name);
  }
  return node;
}
