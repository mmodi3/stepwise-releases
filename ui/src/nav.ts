/** Where Settings was opened from, so that leaving it goes back there. */
let from = "";

export const SETTINGS = "#/settings";

export function openSettings() {
  if (location.hash !== SETTINGS) from = location.hash;
  location.hash = "/settings";
}

export function leaveSettings() {
  location.hash = from && from !== SETTINGS ? from.slice(1) : "/";
}

export const isMac = /Mac|iPhone|iPad/.test(navigator.platform);
